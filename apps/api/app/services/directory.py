"""LDAP directory synchronization.

Security and transaction boundaries:
- The bind credential is resolved only through ``model_gateway.resolve_credential_ref``
  with an explicit ``env:`` / ``dsh:`` / ``file:`` reference. Plaintext references are rejected.
- The whole directory is fetched and validated against ``ldap_max_users`` before any write.
- All database changes (including audit and per-user disable audit rows) share one transaction.
  ``dryRun`` executes the same logic inside a savepoint and rolls it back, so it persists nothing
  (including no audit row and no default scope creation).
- Errors, audit diffs and API payloads never include bind passwords, DNs, emails or raw attributes.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import socket
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlsplit

from ldap3 import NONE, SUBTREE, Connection, Server
from ldap3.core.exceptions import LDAPException
from ldap3.utils.dn import parse_dn
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DBSession

from ..common import audit_event
from ..config import Settings, get_settings
from ..models import Membership, Scope, User
from . import accounts
from .model_gateway import ModelGatewayError, resolve_credential_ref

logger = logging.getLogger("fsr.directory")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ATTRIBUTE_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,127}$")
CREDENTIAL_REF_PREFIXES = ("env:", "dsh:", "file:")
SUBJECT_DN_NAMES = {"entrydn", "dn", "entry_dn"}
SCOPE_ROLES = ("employee", "analyst", "reviewer", "team_lead")
PAGE_SIZE = 500
MAX_FILTER_LENGTH = 500
MAX_MAPPING_TEXT_LENGTH = 50000
MAX_SCOPE_MAPPINGS = 500
MAX_LDAP_USERS_LIMIT = 100000
MAX_TIMEOUT_SECONDS = 120.0


class DirectoryError(Exception):
    """Categorized directory failure. Messages never contain credentials or directory data."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 503,
        *,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retryable = retryable


@dataclass(frozen=True)
class ScopeMapping:
    scope_id: str
    group_dn: str
    role: str


@dataclass
class DirectoryConfig:
    server_url: str
    bind_dn: str
    password_ref: str
    base_dn: str
    base_dn_norm: str
    user_filter: str
    email_attribute: str
    name_attribute: str
    scope_mappings: List[ScopeMapping]
    admin_group: Optional[str]
    allowed_domains: List[str]
    auto_provision: bool
    disable_missing: bool
    max_users: int
    timeout_seconds: float
    issuer: str
    managed_roles: Dict[str, Set[str]] = field(default_factory=dict)


@dataclass
class DirectoryUser:
    subject: str
    email: str
    display_name: str
    groups: Set[str]
    directory_disabled: bool


def _new_counts() -> Dict[str, int]:
    return {
        "directoryEntries": 0,
        "validUsers": 0,
        "created": 0,
        "bound": 0,
        "updated": 0,
        "disabled": 0,
        "skippedInvalidEntry": 0,
        "skippedInvalidEmail": 0,
        "skippedDomainNotAllowed": 0,
        "skippedConflict": 0,
        "skippedProvisioningDisabled": 0,
        "skippedDisabled": 0,
        "skippedDirectoryDisabled": 0,
        "skippedLastAdmin": 0,
        "skippedMissing": 0,
        "skippedEmptyDirectory": 0,
        "membershipsAdded": 0,
        "membershipsRemoved": 0,
        "rolesGranted": 0,
        "rolesRemoved": 0,
        "sessionsRevoked": 0,
        "jobsCancelled": 0,
        "tasksReassigned": 0,
        "deliveriesCancelled": 0,
        "errors": 0,
    }


def _add_error(errors: List[Dict[str, Any]], code: str) -> None:
    for item in errors:
        if item.get("code") == code:
            item["count"] = int(item.get("count") or 0) + 1
            return
    errors.append({"code": code, "count": 1})


def _invalid(message: str) -> DirectoryError:
    return DirectoryError("DIRECTORY_CONFIG_INVALID", message, 422)


def _missing(field_name: str) -> DirectoryError:
    return DirectoryError(
        "DIRECTORY_NOT_CONFIGURED",
        f"LDAP 目录配置不完整（缺少 {field_name}）。",
        503,
    )


def _clean_dn_text(text: str) -> str:
    """Remove optional whitespace around unescaped DN separators, preserving values."""
    out: List[str] = []
    escaped = False
    quoted = False
    index = 0
    while index < len(text):
        char = text[index]
        if escaped:
            out.append(char)
            escaped = False
            index += 1
            continue
        if char == "\\":
            out.append(char)
            escaped = True
            index += 1
            continue
        if char == '"':
            quoted = not quoted
            out.append(char)
            index += 1
            continue
        if not quoted and char in ",=+":
            while out and out[-1] == " ":
                out.pop()
            out.append(char)
            index += 1
            while index < len(text) and text[index] == " ":
                index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out).strip()


def normalize_dn(value: Any) -> str:
    """Canonical, case-insensitive DN string used for subject and group comparison."""
    if isinstance(value, bytes):
        text = value.decode("utf-8", "ignore")
    else:
        text = "" if value is None else str(value)
    cleaned = _clean_dn_text(text.strip())
    if not cleaned:
        raise ValueError("empty dn")
    parts = parse_dn(cleaned)
    if not parts:
        raise ValueError("invalid dn")
    return "".join(
        f"{str(attribute).strip().lower()}={str(attribute_value).strip().lower()}{separator}"
        for attribute, attribute_value, separator in parts
    )


def _require_text(value: Any, field_name: str, max_len: int) -> str:
    if value is None or not str(value).strip():
        raise _missing(field_name)
    text = str(value).strip()
    if len(text) > max_len or any(ord(char) < 32 for char in text):
        raise _invalid(f"LDAP 配置 {field_name} 无效。")
    return text


def _validate_attribute_name(value: Any, field_name: str) -> str:
    text = "" if value is None else str(value).strip()
    if not text:
        raise _invalid(f"LDAP 配置 {field_name} 不能为空。")
    if not ATTRIBUTE_NAME_RE.match(text):
        raise _invalid(f"LDAP 配置 {field_name} 无效。")
    return text


def _parse_scope_mappings(raw: Any) -> List[ScopeMapping]:
    text = "[]" if raw is None else str(raw)
    if len(text) > MAX_MAPPING_TEXT_LENGTH:
        raise _invalid("ldap_scope_mappings 配置过长。")
    try:
        data = json.loads(text or "[]")
    except (TypeError, ValueError):
        raise _invalid("ldap_scope_mappings 必须是合法 JSON 数组。")
    if not isinstance(data, list):
        raise _invalid("ldap_scope_mappings 必须是 JSON 数组。")
    if len(data) > MAX_SCOPE_MAPPINGS:
        raise _invalid("ldap_scope_mappings 条目过多。")
    mappings: List[ScopeMapping] = []
    seen: Set[Tuple[str, str, str]] = set()
    for item in data:
        if not isinstance(item, dict):
            raise _invalid("ldap_scope_mappings 的每一项必须是对象。")
        scope_id = item.get("scopeId")
        group_dn_raw = item.get("groupDn")
        role = item.get("role")
        if not isinstance(scope_id, str) or not scope_id.strip() or len(scope_id.strip()) > 64:
            raise _invalid("ldap_scope_mappings.scopeId 无效。")
        if not isinstance(group_dn_raw, str) or not group_dn_raw.strip() or len(group_dn_raw) > 500:
            raise _invalid("ldap_scope_mappings.groupDn 无效。")
        if not isinstance(role, str) or role.strip() not in SCOPE_ROLES:
            raise _invalid("ldap_scope_mappings.role 仅允许 employee、analyst、reviewer 或 team_lead。")
        try:
            group_dn = normalize_dn(group_dn_raw)
        except Exception:
            raise _invalid("ldap_scope_mappings.groupDn 不是合法 DN。")
        key = (scope_id.strip(), group_dn, role.strip())
        if key in seen:
            continue
        seen.add(key)
        mappings.append(ScopeMapping(scope_id=scope_id.strip(), group_dn=group_dn, role=role.strip()))
    return mappings


def _validate_static(settings: Settings) -> DirectoryConfig:
    if not settings.directory_enabled:
        raise DirectoryError("DIRECTORY_NOT_CONFIGURED", "目录同步未配置。", 503)

    server_url = _require_text(settings.ldap_server_url, "ldap_server_url", 500)
    parts = urlsplit(server_url)
    try:
        port = parts.port
    except ValueError:
        raise _invalid("LDAP 服务器地址端口无效。")
    if (
        parts.scheme.lower() not in ("ldap", "ldaps")
        or not parts.hostname
        or port is not None and not (1 <= port <= 65535)
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or parts.path not in ("", "/")
    ):
        raise _invalid("LDAP 服务器地址必须为 ldap:// 或 ldaps:// 地址。")
    server_host = parts.hostname.lower()
    if ":" in server_host and not server_host.startswith("["):
        server_host = f"[{server_host}]"
    normalized_url = f"{parts.scheme.lower()}://{server_host}"
    if port is not None:
        normalized_url += f":{port}"

    bind_dn = _require_text(settings.ldap_bind_dn, "ldap_bind_dn", 500)
    password_ref = _require_text(settings.ldap_bind_password_ref, "ldap_bind_password_ref", 500)
    if not password_ref.startswith(CREDENTIAL_REF_PREFIXES):
        raise DirectoryError(
            "DIRECTORY_CREDENTIAL_REF_INVALID",
            "LDAP 绑定凭据必须使用 env:/dsh:/file: 引用。",
            422,
        )
    base_dn = _require_text(settings.ldap_base_dn, "ldap_base_dn", 500)
    try:
        base_dn_norm = normalize_dn(base_dn)
    except Exception:
        raise _invalid("ldap_base_dn 不是合法 DN。")

    user_filter = "" if settings.ldap_user_filter is None else str(settings.ldap_user_filter).strip()
    if (
        not user_filter
        or len(user_filter) > MAX_FILTER_LENGTH
        or any(ord(char) < 32 for char in user_filter)
        or not user_filter.startswith("(")
        or not user_filter.endswith(")")
    ):
        raise _invalid("ldap_user_filter 不能为空且必须是合法长度的 LDAP 过滤器。")

    email_attribute = _validate_attribute_name(settings.ldap_email_attribute, "ldap_email_attribute")
    name_attribute = _validate_attribute_name(settings.ldap_name_attribute, "ldap_name_attribute")
    subject_attribute = (
        "entryDN" if settings.ldap_subject_attribute is None else str(settings.ldap_subject_attribute).strip()
    )
    if subject_attribute.lower() not in SUBJECT_DN_NAMES:
        raise _invalid("ldap_subject_attribute 仅支持 entryDN（以稳定 DN 作为 subject）。")

    mappings = _parse_scope_mappings(settings.ldap_scope_mappings)
    admin_group: Optional[str] = None
    if settings.ldap_admin_group is not None and str(settings.ldap_admin_group).strip():
        raw_admin_group = str(settings.ldap_admin_group).strip()
        if len(raw_admin_group) > 500:
            raise _invalid("ldap_admin_group 配置过长。")
        try:
            admin_group = normalize_dn(raw_admin_group)
        except Exception:
            raise _invalid("ldap_admin_group 不是合法 DN。")

    allowed_domains: List[str] = []
    for item in str(settings.ldap_allowed_domains or "").split(","):
        domain = item.strip().lower().lstrip("@")
        if not domain:
            continue
        if len(domain) > 255 or any(char.isspace() for char in domain) or "@" in domain:
            raise _invalid("ldap_allowed_domains 配置无效。")
        if domain not in allowed_domains:
            allowed_domains.append(domain)

    max_users = settings.ldap_max_users
    if isinstance(max_users, bool) or not isinstance(max_users, int) or not (1 <= max_users <= MAX_LDAP_USERS_LIMIT):
        raise _invalid("ldap_max_users 必须是 1 到 100000 之间的整数。")
    timeout_raw = settings.ldap_timeout_seconds
    try:
        timeout = float(timeout_raw)
    except (TypeError, ValueError):
        raise _invalid("ldap_timeout_seconds 必须是正数。")
    if not math.isfinite(timeout) or timeout <= 0 or timeout > MAX_TIMEOUT_SECONDS:
        raise _invalid("ldap_timeout_seconds 必须是正的有限秒数。")

    issuer = "ldap:" + hashlib.sha256(
        f"{normalized_url}\n{base_dn_norm}".encode("utf-8")
    ).hexdigest()[:32]
    managed_roles: Dict[str, Set[str]] = {}
    for mapping in mappings:
        managed_roles.setdefault(mapping.scope_id, set()).add(mapping.role)
    return DirectoryConfig(
        server_url=server_url,
        bind_dn=bind_dn,
        password_ref=password_ref,
        base_dn=base_dn,
        base_dn_norm=base_dn_norm,
        user_filter=user_filter,
        email_attribute=email_attribute,
        name_attribute=name_attribute,
        scope_mappings=mappings,
        admin_group=admin_group,
        allowed_domains=allowed_domains,
        auto_provision=bool(settings.ldap_auto_provision),
        disable_missing=bool(settings.ldap_disable_missing),
        max_users=max_users,
        timeout_seconds=timeout,
        issuer=issuer,
        managed_roles=managed_roles,
    )


def _resolve_bind_password(password_ref: str) -> str:
    ref = (password_ref or "").strip()
    if not ref:
        raise _missing("ldap_bind_password_ref")
    if not ref.startswith(CREDENTIAL_REF_PREFIXES):
        raise DirectoryError(
            "DIRECTORY_CREDENTIAL_REF_INVALID",
            "LDAP 绑定凭据必须使用 env:/dsh:/file: 引用。",
            422,
        )
    try:
        secret = resolve_credential_ref(ref)
    except ModelGatewayError:
        raise DirectoryError("DIRECTORY_CREDENTIAL_UNAVAILABLE", "LDAP 绑定凭据无法解析。", 503)
    except Exception:
        raise DirectoryError("DIRECTORY_CREDENTIAL_UNAVAILABLE", "LDAP 绑定凭据无法解析。", 503)
    if not isinstance(secret, str) or not secret:
        raise DirectoryError("DIRECTORY_CREDENTIAL_UNAVAILABLE", "LDAP 绑定凭据无法解析。", 503)
    return secret


def is_configured(settings: Optional[Settings] = None, db: Optional[DBSession] = None) -> bool:
    """True only when directory sync is enabled, structurally valid and its credential resolves."""
    current = settings or get_settings()
    try:
        cfg = _validate_static(current)
        _resolve_bind_password(cfg.password_ref)
        if db is not None:
            _validate_scope_mappings(db, cfg)
        return True
    except Exception:
        return False


def _validate_scope_mappings(db: DBSession, cfg: DirectoryConfig) -> None:
    for mapping in cfg.scope_mappings:
        if db.get(Scope, mapping.scope_id) is None:
            raise DirectoryError("DIRECTORY_CONFIG_INVALID", "scope 映射引用了不存在的范围。", 422)


def _safe_unbind(conn: Any) -> None:
    try:
        conn.unbind()
    except Exception:
        pass


def _connect_ldap(cfg: DirectoryConfig, password: str) -> Any:
    """Create and bind a non-raising ldap3 connection. Tests monkeypatch this function."""
    timeout = cfg.timeout_seconds
    try:
        server = Server(cfg.server_url, get_info=NONE, connect_timeout=timeout)
        conn = Connection(
            server,
            user=cfg.bind_dn,
            password=password,
            receive_timeout=timeout,
            raise_exceptions=False,
            auto_bind=False,
        )
    except (socket.timeout, TimeoutError):
        raise DirectoryError("DIRECTORY_TIMEOUT", "目录服务连接超时。", 503, retryable=True)
    except Exception as exc:
        logger.warning("LDAP setup failed type=%s", type(exc).__name__)
        raise DirectoryError("DIRECTORY_UNAVAILABLE", "无法连接目录服务。", 502, retryable=True)
    try:
        opened = conn.open()
    except (socket.timeout, TimeoutError):
        raise DirectoryError("DIRECTORY_TIMEOUT", "目录服务连接超时。", 503, retryable=True)
    except Exception as exc:
        logger.warning("LDAP open failed type=%s", type(exc).__name__)
        raise DirectoryError("DIRECTORY_UNAVAILABLE", "无法连接目录服务。", 502, retryable=True)
    if not opened:
        _safe_unbind(conn)
        raise DirectoryError("DIRECTORY_UNAVAILABLE", "无法连接目录服务。", 502, retryable=True)
    try:
        bound = conn.bind()
    except (socket.timeout, TimeoutError):
        _safe_unbind(conn)
        raise DirectoryError("DIRECTORY_TIMEOUT", "目录服务连接超时。", 503, retryable=True)
    except Exception as exc:
        logger.warning("LDAP bind failed type=%s", type(exc).__name__)
        _safe_unbind(conn)
        raise DirectoryError("DIRECTORY_BIND_FAILED", "目录服务绑定失败，请检查绑定凭据。", 503)
    if not bound or not getattr(conn, "bound", False):
        _safe_unbind(conn)
        raise DirectoryError("DIRECTORY_BIND_FAILED", "目录服务绑定失败，请检查绑定凭据。", 503)
    return conn


def _fetch_entries(conn: Any, cfg: DirectoryConfig) -> List[Dict[str, Any]]:
    attributes = list(
        dict.fromkeys(
            [cfg.email_attribute, cfg.name_attribute, "cn", "memberOf", "userAccountControl"]
        )
    )
    raw_items: List[Dict[str, Any]] = []
    try:
        pages = conn.extend.standard.paged_search(
            search_base=cfg.base_dn,
            search_filter=cfg.user_filter,
            search_scope=SUBTREE,
            attributes=attributes,
            paged_size=PAGE_SIZE,
            generator=True,
        )
        for item in pages:
            if not isinstance(item, dict):
                continue
            item_type = item.get("type")
            if item_type is not None and item_type != "searchResEntry":
                continue
            raw_items.append(item)
            if len(raw_items) > cfg.max_users:
                raise DirectoryError(
                    "DIRECTORY_TOO_MANY_USERS",
                    f"目录用户数超过上限 {cfg.max_users}，未写入任何变更。",
                    422,
                )
    except DirectoryError:
        raise
    except (socket.timeout, TimeoutError):
        raise DirectoryError("DIRECTORY_TIMEOUT", "目录搜索超时。", 503, retryable=True)
    except (LDAPException, OSError) as exc:
        logger.warning("LDAP search failed type=%s", type(exc).__name__)
        raise DirectoryError("DIRECTORY_SEARCH_FAILED", "目录搜索失败，未写入任何变更。", 502, retryable=True)
    result = getattr(conn, "result", None)
    if isinstance(result, dict) and result.get("result") not in (None, 0):
        raise DirectoryError("DIRECTORY_SEARCH_FAILED", "目录搜索失败，未写入任何变更。", 502, retryable=True)
    return raw_items


def _as_text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "ignore").strip()
    if isinstance(value, str):
        return value.strip()
    if value is None:
        return ""
    return str(value).strip()


def _attr_values(attrs: Any, name: str) -> List[Any]:
    if attrs is None or not hasattr(attrs, "items"):
        return []
    if name in attrs:
        value = attrs[name]
    else:
        lowered = name.lower()
        value = None
        found = False
        for key, candidate in attrs.items():
            if str(key).lower() == lowered:
                value = candidate
                found = True
                break
        if not found:
            return []
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _first_text(attrs: Any, name: str) -> str:
    for value in _attr_values(attrs, name):
        text = _as_text(value)
        if text:
            return text
    return ""


def _first_int(attrs: Any, name: str) -> Optional[int]:
    for value in _attr_values(attrs, name):
        text = _as_text(value)
        if not text:
            continue
        try:
            return int(text, 0)
        except ValueError:
            continue
    return None


def _clean_display_name(value: str, email: str) -> str:
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", value or "")
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        text = email.split("@", 1)[0] or "user"
    return text[:120]


def _parse_entries(
    raw_items: List[Dict[str, Any]],
    cfg: DirectoryConfig,
    counts: Dict[str, int],
    errors: List[Dict[str, Any]],
) -> Tuple[Set[str], List[DirectoryUser]]:
    present: Set[str] = set()
    accepted: List[DirectoryUser] = []
    counts["directoryEntries"] = len(raw_items)
    for item in raw_items:
        attrs = item.get("attributes")
        if attrs is None or not hasattr(attrs, "items") or len(attrs) == 0:
            attrs = item.get("raw_attributes") or {}
        dn_raw = item.get("dn")
        if not dn_raw:
            dn_raw = _first_text(attrs, "entryDN") or item.get("raw_dn")
        dn_text = _as_text(dn_raw)
        try:
            subject = normalize_dn(dn_text)
        except Exception:
            counts["skippedInvalidEntry"] += 1
            _add_error(errors, "INVALID_ENTRY_DN")
            continue
        if len(subject) > 255:
            counts["skippedInvalidEntry"] += 1
            _add_error(errors, "INVALID_ENTRY_DN")
            continue
        present.add(subject)

        email = _first_text(attrs, cfg.email_attribute).lower()
        if len(email) > 255 or not EMAIL_RE.match(email):
            counts["skippedInvalidEmail"] += 1
            continue
        if cfg.allowed_domains:
            domain = email.rsplit("@", 1)[1]
            if domain not in cfg.allowed_domains:
                counts["skippedDomainNotAllowed"] += 1
                continue

        display_name = _first_text(attrs, cfg.name_attribute) or _first_text(attrs, "cn")
        display_name = _clean_display_name(display_name, email)
        groups: Set[str] = set()
        for raw_group in _attr_values(attrs, "memberOf"):
            group_text = _as_text(raw_group)
            if not group_text:
                continue
            try:
                groups.add(normalize_dn(group_text))
            except Exception:
                continue
        uac = _first_int(attrs, "userAccountControl")
        accepted.append(
            DirectoryUser(
                subject=subject,
                email=email,
                display_name=display_name,
                groups=groups,
                directory_disabled=bool(uac is not None and (uac & 2)),
            )
        )
    counts["validUsers"] = len(accepted)
    return present, accepted


class _Sync:
    def __init__(
        self,
        db: DBSession,
        cfg: DirectoryConfig,
        actor: User,
        request: Optional[Any],
        counts: Dict[str, int],
    ) -> None:
        self.db = db
        self.cfg = cfg
        self.actor = actor
        self.request = request
        self.counts = counts

    def in_admin_group(self, entry: DirectoryUser) -> bool:
        return bool(self.cfg.admin_group and self.cfg.admin_group in entry.groups)

    def reconcile_memberships(self, user: User, entry: DirectoryUser) -> bool:
        changed = False
        for scope_id, managed_roles in self.cfg.managed_roles.items():
            rows = self.db.scalars(
                select(Membership).where(
                    Membership.user_id == user.id,
                    Membership.scope_id == scope_id,
                )
            ).all()
            existing_by_role = {row.role: row for row in rows}
            desired = {
                mapping.role
                for mapping in self.cfg.scope_mappings
                if mapping.scope_id == scope_id and mapping.group_dn in entry.groups
            }
            for role in sorted(managed_roles):
                current = existing_by_role.get(role)
                if role in desired:
                    if current is None:
                        self.db.add(
                            Membership(
                                user_id=user.id,
                                scope_id=scope_id,
                                role=role,
                                is_responsible=False,
                            )
                        )
                        self.counts["membershipsAdded"] += 1
                        changed = True
                elif current is not None:
                    self.db.delete(current)
                    self.counts["membershipsRemoved"] += 1
                    changed = True
        if changed:
            self.db.flush()
        return changed

    def reconcile_user(self, user: User, entry: DirectoryUser) -> bool:
        counts = self.counts
        changed = False
        policy_changed = False
        target_email = entry.email

        if (user.email or "").lower() != target_email:
            other = self.db.scalar(
                select(User).where(
                    func.lower(User.email) == target_email,
                    User.id != user.id,
                )
            )
            if other is not None:
                counts["skippedConflict"] += 1
                return False

        if entry.display_name and user.display_name != entry.display_name:
            user.display_name = entry.display_name
            changed = True
        if (user.email or "") != target_email:
            user.email = target_email
            policy_changed = True
            changed = True

        roles = list(user.roles or [])
        desired_admin = self.in_admin_group(entry)
        if desired_admin and "admin" not in roles:
            user.roles = roles + ["admin"]
            counts["rolesGranted"] += 1
            policy_changed = True
            changed = True
        elif not desired_admin and "admin" in roles:
            if accounts.has_other_active_admin(self.db, user):
                user.roles = [role for role in roles if role != "admin"]
                counts["rolesRemoved"] += 1
                policy_changed = True
                changed = True
            else:
                counts["skippedLastAdmin"] += 1

        if self.reconcile_memberships(user, entry):
            policy_changed = True
            changed = True
        if policy_changed:
            user.policy_version = int(user.policy_version or 1) + 1
        if changed:
            self.db.flush()
        return changed

    def disable(self, user: User, reason: str) -> None:
        try:
            outcome = accounts.disable_user_account(
                self.db,
                user,
                self.actor,
                request=self.request,
                reason=reason,
            )
        except accounts.LastAdminError:
            self.counts["skippedLastAdmin"] += 1
            return
        self.counts["disabled"] += 1
        self.counts["sessionsRevoked"] += outcome.sessions_revoked
        self.counts["jobsCancelled"] += outcome.cancelled_jobs
        self.counts["tasksReassigned"] += outcome.reassigned_tasks
        self.counts["deliveriesCancelled"] += outcome.cancelled_deliveries

    def create_user(self, entry: DirectoryUser) -> None:
        in_admin = self.in_admin_group(entry)
        user = User(
            email=entry.email,
            display_name=entry.display_name,
            password_hash=None,
            status="active",
            roles=["admin"] if in_admin else [],
            issuer=self.cfg.issuer,
            subject=entry.subject,
            policy_version=1,
        )
        self.db.add(user)
        self.db.flush()
        self.counts["created"] += 1

        from ..seed import ensure_default_company

        company = ensure_default_company(self.db)
        self.db.add(
            Membership(
                user_id=user.id,
                scope_id=company.id,
                role="employee",
                is_responsible=in_admin,
            )
        )
        self.counts["membershipsAdded"] += 1
        self.db.flush()
        self.reconcile_memberships(user, entry)

    def apply_entry(self, entry: DirectoryUser) -> None:
        db = self.db
        counts = self.counts
        user = db.scalar(
            select(User).where(
                User.issuer == self.cfg.issuer,
                User.subject == entry.subject,
            )
        )
        if user is not None:
            if user.status != "active":
                counts["skippedDisabled"] += 1
                return
            if entry.directory_disabled:
                self.disable(user, "directory_disabled")
                return
            if self.reconcile_user(user, entry):
                counts["updated"] += 1
            return

        by_email = db.scalar(select(User).where(func.lower(User.email) == entry.email))
        if by_email is not None:
            if by_email.status != "active":
                counts["skippedDisabled"] += 1
                return
            if (by_email.issuer or "").strip() or (by_email.subject or "").strip():
                counts["skippedConflict"] += 1
                return
            by_email.issuer = self.cfg.issuer
            by_email.subject = entry.subject
            by_email.policy_version = int(by_email.policy_version or 1) + 1
            db.flush()
            if entry.directory_disabled:
                counts["bound"] += 1
                self.disable(by_email, "directory_disabled")
                return
            self.reconcile_user(by_email, entry)
            counts["bound"] += 1
            return

        if entry.directory_disabled:
            counts["skippedDirectoryDisabled"] += 1
            return
        if not self.cfg.auto_provision:
            counts["skippedProvisioningDisabled"] += 1
            return
        self.create_user(entry)

    def apply(
        self,
        present: Set[str],
        accepted: List[DirectoryUser],
        disable_missing: bool,
    ) -> bool:
        for entry in accepted:
            self.apply_entry(entry)

        active_ldap_users = [
            user
            for user in self.db.scalars(select(User).where(User.status == "active")).all()
            if (user.issuer or "").startswith("ldap:")
        ]
        missing: List[User] = []
        for user in active_ldap_users:
            stored_subject = (user.subject or "").strip()
            if not stored_subject:
                continue
            try:
                subject_key = normalize_dn(stored_subject)
            except Exception:
                subject_key = stored_subject.lower()
            if subject_key not in present:
                missing.append(user)

        if not accepted:
            if disable_missing:
                self.counts["skippedEmptyDirectory"] += len(missing)
            else:
                self.counts["skippedMissing"] += len(missing)
            return True
        if not disable_missing:
            self.counts["skippedMissing"] += len(missing)
            return False
        for user in missing:
            self.disable(user, "directory_missing")
        return False


def _result_payload(
    cfg: DirectoryConfig,
    dry_run: bool,
    disable_missing: bool,
    counts: Dict[str, int],
    errors: List[Dict[str, Any]],
    empty_directory: bool,
) -> Dict[str, Any]:
    clean_counts = {key: int(value) for key, value in counts.items()}
    return {
        "mode": "ldap",
        "issuer": cfg.issuer,
        "dryRun": bool(dry_run),
        "applied": not dry_run,
        "disableMissing": bool(disable_missing),
        "emptyDirectory": bool(empty_directory),
        "result": "dry_run" if dry_run else "ok",
        "counts": clean_counts,
        "summary": {
            key: clean_counts[key]
            for key in (
                "created",
                "bound",
                "updated",
                "disabled",
                "membershipsAdded",
                "membershipsRemoved",
                "skippedInvalidEmail",
                "skippedConflict",
            )
        },
        "errors": [dict(item) for item in errors],
    }


def _safe_rollback(db: DBSession) -> None:
    try:
        db.rollback()
    except Exception:
        pass


def _record_failure(
    db: DBSession,
    request: Optional[Any],
    actor: User,
    dry_run: bool,
    disable_missing: bool,
    code: str,
) -> None:
    if dry_run:
        logger.warning("LDAP directory sync failed code=%s (dryRun, no audit persisted)", code)
        return
    try:
        audit_event(
            db,
            request,
            actor,
            "directory.sync",
            "directory",
            "ldap",
            result="failed",
            diff={
                "mode": "ldap",
                "dryRun": False,
                "disableMissing": bool(disable_missing),
                "counts": _new_counts(),
                "errors": [{"code": code}],
                "result": "failed",
            },
        )
        db.commit()
    except Exception:
        _safe_rollback(db)
        logger.warning("LDAP directory failure audit could not be recorded code=%s", code)


def sync_directory(
    db: DBSession,
    actor: User,
    request: Optional[Any] = None,
    *,
    dry_run: bool = False,
    disable_missing: Optional[bool] = None,
    settings: Optional[Settings] = None,
) -> Dict[str, Any]:
    current = settings or get_settings()
    effective_disable_missing = (
        bool(current.ldap_disable_missing) if disable_missing is None else bool(disable_missing)
    )
    counts = _new_counts()
    errors: List[Dict[str, Any]] = []
    empty_directory = False
    try:
        cfg = _validate_static(current)
        password = _resolve_bind_password(cfg.password_ref)
        _validate_scope_mappings(db, cfg)

        conn = None
        try:
            conn = _connect_ldap(cfg, password)
            raw_items = _fetch_entries(conn, cfg)
        finally:
            if conn is not None:
                _safe_unbind(conn)

        present, accepted = _parse_entries(raw_items, cfg, counts, errors)
        counts["errors"] = sum(int(item.get("count") or 0) for item in errors)
        state = _Sync(db, cfg, actor, request, counts)

        if dry_run:
            savepoint = db.begin_nested()
            try:
                empty_directory = state.apply(present, accepted, effective_disable_missing)
            except Exception:
                savepoint.rollback()
                _safe_rollback(db)
                raise
            savepoint.rollback()
            db.rollback()
            return _result_payload(
                cfg, True, effective_disable_missing, counts, errors, empty_directory
            )

        try:
            empty_directory = state.apply(present, accepted, effective_disable_missing)
            audit_event(
                db,
                request,
                actor,
                "directory.sync",
                "directory",
                "ldap",
                result="ok",
                diff={
                    "mode": "ldap",
                    "issuer": cfg.issuer,
                    "dryRun": False,
                    "disableMissing": bool(effective_disable_missing),
                    "emptyDirectory": bool(empty_directory),
                    "counts": {key: int(value) for key, value in counts.items()},
                    "errors": [dict(item) for item in errors],
                    "result": "ok",
                },
            )
            db.commit()
        except Exception:
            _safe_rollback(db)
            raise
        return _result_payload(
            cfg, False, effective_disable_missing, counts, errors, empty_directory
        )
    except DirectoryError as exc:
        _safe_rollback(db)
        _record_failure(db, request, actor, dry_run, effective_disable_missing, exc.code)
        raise
    except Exception as exc:
        _safe_rollback(db)
        logger.warning("LDAP directory sync failed type=%s", type(exc).__name__)
        _record_failure(db, request, actor, dry_run, effective_disable_missing, "DIRECTORY_SYNC_FAILED")
        raise DirectoryError(
            "DIRECTORY_SYNC_FAILED",
            "目录同步失败，未写入任何变更。",
            500,
            retryable=True,
        ) from exc
