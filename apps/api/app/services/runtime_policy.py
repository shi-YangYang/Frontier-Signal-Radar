from __future__ import annotations

import copy
import math
import os
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from ..config import get_settings
from ..models import AppSetting

POLICY_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "retention": {"postDays": 365, "auditDays": 730, "exportDays": 30},
    "model_budget": {"dailyBudgetUsd": 20.0},
    "outbound": {"externalDeliveryEnabled": False},
    "security": {"sessionCookieSecureInProduction": True},
    "features": {"demoData": False},
}

_RETENTION_ALIASES = {
    "postDays": ("postDays", "post_days"),
    "auditDays": ("auditDays", "audit_days"),
    "exportDays": ("exportDays", "export_days"),
}
_BUDGET_ALIASES = (
    "dailyBudgetUsd",
    "daily_budget_usd",
    "dailyLimitUsd",
    "limitUsd",
    "budgetUsd",
    "value",
)


def _env_optional_int(name: str) -> Optional[int]:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return None
    try:
        return max(0, int(str(raw).strip()))
    except (TypeError, ValueError):
        return None


def _as_bool(value: Any, default: bool, *, strict: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("1", "true", "yes", "on"):
            return True
        if low in ("0", "false", "no", "off"):
            return False
    if strict:
        raise ValueError("必须是布尔值")
    return default


def _as_nonnegative_int(value: Any, default: int, *, strict: bool = False) -> int:
    if isinstance(value, bool):
        if strict:
            raise ValueError("必须是非负整数")
        return default
    try:
        if isinstance(value, float):
            if not value.is_integer():
                raise ValueError
            number = int(value)
        elif isinstance(value, str):
            text = value.strip()
            if not text:
                raise ValueError
            number = int(text)
        else:
            number = int(value)
    except (TypeError, ValueError):
        if strict:
            raise ValueError("必须是非负整数")
        return default
    if number < 0:
        if strict:
            raise ValueError("不能小于 0")
        return default
    return number


def _as_nonnegative_float(value: Any, default: float, *, strict: bool = False) -> float:
    if isinstance(value, bool):
        if strict:
            raise ValueError("必须是非负数字")
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        if strict:
            raise ValueError("必须是非负数字")
        return default
    if not math.isfinite(number) or number < 0:
        if strict:
            raise ValueError("必须是不小于 0 的有限数字")
        return default
    return number


def _first_present(raw: dict, aliases: Tuple[str, ...]) -> Tuple[bool, Any]:
    for alias in aliases:
        if alias in raw and raw[alias] is not None:
            return True, raw[alias]
    return False, None


def normalize_section(
    key: str,
    raw: Any,
    base: Optional[dict] = None,
    *,
    strict: bool = False,
) -> Dict[str, Any]:
    """Normalize a persisted policy section and ignore unsupported legacy fields."""
    out = copy.deepcopy(base if base is not None else POLICY_DEFAULTS.get(key, {}))
    if key not in POLICY_DEFAULTS:
        return copy.deepcopy(raw) if isinstance(raw, dict) else {"value": raw}
    if raw is None:
        return out
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("策略值必须是对象")
        return out
    if key == "retention":
        for field, aliases in _RETENTION_ALIASES.items():
            present, value = _first_present(raw, aliases)
            if present:
                out[field] = _as_nonnegative_int(value, int(out.get(field, POLICY_DEFAULTS[key][field])), strict=strict)
    elif key == "model_budget":
        present, value = _first_present(raw, _BUDGET_ALIASES)
        if present:
            out["dailyBudgetUsd"] = _as_nonnegative_float(
                value, float(out.get("dailyBudgetUsd", 20.0)), strict=strict
            )
    elif key == "outbound":
        present, value = _first_present(raw, ("externalDeliveryEnabled", "external_delivery_enabled", "value"))
        if present:
            out["externalDeliveryEnabled"] = _as_bool(
                value, bool(out.get("externalDeliveryEnabled", False)), strict=strict
            )
    elif key == "security":
        present, value = _first_present(
            raw, ("sessionCookieSecureInProduction", "session_cookie_secure_in_production", "value")
        )
        if present:
            out["sessionCookieSecureInProduction"] = _as_bool(
                value, bool(out.get("sessionCookieSecureInProduction", True)), strict=strict
            )
    elif key == "features":
        present, value = _first_present(raw, ("demoData", "demo_data"))
        if present:
            out["demoData"] = _as_bool(value, bool(out.get("demoData", False)), strict=strict)
        # allowPublicRegistration is intentionally unsupported and never persisted/exposed.
    return out


def _stored_rows(db: DBSession) -> Dict[str, AppSetting]:
    rows = db.scalars(select(AppSetting).where(AppSetting.key.in_(list(POLICY_DEFAULTS)))).all()
    return {row.key: row for row in rows}


def policy_settings(db: DBSession, *, stored: Optional[Dict[str, AppSetting]] = None) -> Dict[str, Dict[str, Any]]:
    settings = copy.deepcopy(POLICY_DEFAULTS)
    rows = stored if stored is not None else _stored_rows(db)
    for key in POLICY_DEFAULTS:
        row = rows.get(key)
        if row is not None:
            settings[key] = normalize_section(key, row.value, settings[key], strict=False)
    return settings


def _retention_values(settings: Dict[str, Dict[str, Any]], rows: Dict[str, AppSetting]) -> Dict[str, int]:
    raw = rows["retention"].value if "retention" in rows and isinstance(rows["retention"].value, dict) else {}
    generic = _env_optional_int("FSR_RETENTION_DAYS")
    env_names = {
        "postDays": ("FSR_RETENTION_POST_DAYS", 365),
        "auditDays": ("FSR_RETENTION_AUDIT_DAYS", 730),
        "exportDays": ("FSR_RETENTION_EXPORT_DAYS", 30),
    }
    out: Dict[str, int] = {}
    for field, aliases in _RETENTION_ALIASES.items():
        present, _ = _first_present(raw, aliases)
        if present:
            out[field] = int(settings["retention"][field])
            continue
        env_name, default = env_names[field]
        value = _env_optional_int(env_name)
        if value is None:
            value = generic
        out[field] = default if value is None else value
    return out


def _budget_value(settings: Dict[str, Dict[str, Any]], rows: Dict[str, AppSetting]) -> float:
    raw = rows["model_budget"].value if "model_budget" in rows and isinstance(rows["model_budget"].value, dict) else {}
    present, _ = _first_present(raw, _BUDGET_ALIASES)
    if present:
        return float(settings["model_budget"]["dailyBudgetUsd"])
    return max(0.0, float(get_settings().model_daily_budget_usd))


def retention_days(db: DBSession) -> Dict[str, int]:
    rows = _stored_rows(db)
    settings = policy_settings(db, stored=rows)
    return _retention_values(settings, rows)


def model_daily_budget(db: DBSession) -> float:
    rows = _stored_rows(db)
    settings = policy_settings(db, stored=rows)
    return _budget_value(settings, rows)


def external_delivery_status(
    db: DBSession, *, stored: Optional[Dict[str, AppSetting]] = None
) -> Dict[str, Any]:
    rows = stored if stored is not None else _stored_rows(db)
    settings = policy_settings(db, stored=rows)
    policy_enabled = bool(settings["outbound"]["externalDeliveryEnabled"])
    env_enabled = bool(get_settings().external_delivery_enabled)
    return {
        "enabled": bool(policy_enabled and env_enabled),
        "policyEnabled": policy_enabled,
        "envEnabled": env_enabled,
        "relation": "and",
    }


def cookie_security_status(
    db: DBSession, *, stored: Optional[Dict[str, AppSetting]] = None
) -> Dict[str, Any]:
    rows = stored if stored is not None else _stored_rows(db)
    settings = policy_settings(db, stored=rows)
    production = get_settings().env == "production"
    policy_value = bool(settings["security"]["sessionCookieSecureInProduction"])
    return {
        "enabled": bool(production and policy_value),
        "policyValue": policy_value,
        "production": production,
    }


def session_cookie_secure(db: DBSession) -> bool:
    return bool(cookie_security_status(db)["enabled"])


def demo_data_enabled(db: DBSession, *, stored: Optional[Dict[str, AppSetting]] = None) -> bool:
    rows = stored if stored is not None else _stored_rows(db)
    settings = policy_settings(db, stored=rows)
    return bool(get_settings().demo_data or settings["features"]["demoData"])


def get_effective_policies(db: DBSession) -> Dict[str, Dict[str, Any]]:
    rows = _stored_rows(db)
    settings = policy_settings(db, stored=rows)
    retention = _retention_values(settings, rows)
    budget = _budget_value(settings, rows)
    outbound = external_delivery_status(db, stored=rows)
    cookie = cookie_security_status(db, stored=rows)
    demo_policy = bool(settings["features"]["demoData"])
    demo_env = bool(get_settings().demo_data)
    return {
        "retention": {
            **retention,
            "policyValue": copy.deepcopy(settings["retention"]),
            "source": "database" if "retention" in rows else "environment",
        },
        "model_budget": {
            "dailyBudgetUsd": budget,
            "policyValue": settings["model_budget"]["dailyBudgetUsd"],
            "envDefault": float(get_settings().model_daily_budget_usd),
            "source": "database" if "model_budget" in rows else "environment",
        },
        "outbound": outbound,
        "security": cookie,
        "features": {
            "demoData": bool(demo_env or demo_policy),
            "policyValue": demo_policy,
            "envEnabled": demo_env,
            "publicRegistrationSupported": False,
        },
    }
