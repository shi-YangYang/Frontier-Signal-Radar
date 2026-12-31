from __future__ import annotations

import copy
import csv
import io
import os
import re
from datetime import date, datetime, time, timedelta, timezone
from html import escape as html_escape
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DBSession

from ..common import (
    audit_event,
    body_dict,
    decode_cursor,
    encode_cursor,
    found_or_404,
    idempotent,
    iso,
    limit_param,
    optional_text,
    parse_bool,
    parse_dt,
    parse_int,
    pick,
    require_text,
    validation_error,
    wrap,
)
from ..config import get_settings
from ..db import get_db, utcnow
from ..domain import (
    audience_can_read_object,
    check_refs_audience,
    has_review_role,
    has_scope_lead_role,
    normalize_refs,
    notify_user,
    reopen_tasks_for_refs,
    resolve_refs,
    reviewers_for_scope,
)
from ..models import (
    Event,
    EventEvidence,
    Evidence,
    Report,
    ReportEdition,
    ReportExport,
    ReportSchedule,
    ReportTemplate,
    Scope,
    Task,
    User,
)
from ..policy import can_action, can_read, readable_condition, scope_ancestors, user_memberships, visible_scope_ids
from ..security import ApiError, get_current_user, safe_filename
from ..serializers import edition_dict, export_dict, report_dict

router = APIRouter()
FORMATS = {"markdown", "csv", "html", "pdf"}
EXPORT_EXTENSIONS = {"markdown": "md", "csv": "csv", "html": "html", "pdf": "pdf"}
CADENCES = {"daily", "weekly", "monthly"}
PUBLISHED_STATES = {"published", "corrected", "withdrawn", "superseded"}
DEFAULT_SECTIONS = [
    {"key": "summary", "title": "摘要", "body": ""},
    {"key": "changes", "title": "关键变化", "body": ""},
    {"key": "impacts", "title": "影响与假设", "body": ""},
    {"key": "actions", "title": "待办", "body": ""},
    {"key": "sources", "title": "来源与缺口", "body": ""},
]
DEFAULT_TEMPLATE_SECTIONS = [
    {"key": "summary", "title": "摘要"},
    {"key": "changes", "title": "关键变化"},
    {"key": "impacts", "title": "影响与假设"},
    {"key": "competitors", "title": "竞品对比"},
    {"key": "actions", "title": "待办"},
    {"key": "sources", "title": "来源与缺口"},
]


def _template_dict(template: ReportTemplate) -> dict:
    return {
        "id": template.id,
        "name": template.name,
        "kind": template.kind,
        "sections": template.sections or [],
        "scopeId": template.scope_id,
        "createdAt": iso(template.created_at),
        "updatedAt": iso(template.updated_at),
    }


def _can_manage_templates(db: DBSession, user, scope_id: str) -> bool:
    if user is None or user.status != "active":
        return False
    if "admin" in (user.roles or []):
        return True
    scope = db.get(Scope, scope_id)
    if scope is None or scope_id not in visible_scope_ids(db, user):
        return False
    if has_scope_lead_role(db, user, scope_id):
        return True
    ancestors = scope_ancestors(db, scope_id)
    if scope.kind in ("company", "personal"):
        eligible = {scope.id}
    else:
        eligible = {item.id for item in ancestors if item.kind != "company"}
    if any(
        m.scope_id in eligible and m.role in ("analyst", "team_lead", "reviewer")
        for m in user_memberships(db, user.id)
    ):
        return True
    return can_action(db, user, scope_id, "report:publish")


def _normalize_template_sections(value: Any) -> List[dict]:
    if not isinstance(value, list):
        raise validation_error("sections", "sections 必须是数组。", "type_error")
    if not value:
        raise validation_error("sections", "模板至少需要一个章节。", "required")
    if len(value) > 50:
        raise validation_error("sections", "模板章节不能超过 50 个。", "too_many")
    out: List[dict] = []
    for idx, item in enumerate(value):
        if isinstance(item, str):
            title = item.strip()
            if not title:
                raise validation_error("sections", "章节标题不能为空。", "required")
            key = f"section-{idx + 1}"
        elif isinstance(item, dict):
            raw_key = item.get("key")
            if raw_key is None or (isinstance(raw_key, str) and not raw_key.strip()):
                key = f"section-{idx + 1}"
            elif isinstance(raw_key, str):
                key = raw_key.strip()
            else:
                raise validation_error("sections", "章节 key 必须是字符串。", "type_error")
            raw_title = item.get("title")
            if raw_title is None or (isinstance(raw_title, str) and not raw_title.strip()):
                raise validation_error("sections", "章节 title 不能为空。", "required")
            if not isinstance(raw_title, str):
                raise validation_error("sections", "章节 title 必须是字符串。", "type_error")
            title = raw_title.strip()
        else:
            raise validation_error("sections", "每个章节必须是字符串或对象。", "type_error")
        if len(key) > 80:
            raise validation_error("sections", "章节 key 长度不能超过 80。", "too_long")
        if len(title) > 200:
            raise validation_error("sections", "章节标题长度不能超过 200。", "too_long")
        out.append({"key": key, "title": title})
    return out


def _audience(db: DBSession, report: Report, edition: ReportEdition) -> Tuple[str, str]:
    return edition.audience_scope_id or report.scope_id, edition.audience_classification or report.classification


def _can_read_edition(db: DBSession, user, report: Report, edition: ReportEdition) -> bool:
    scope_id, classification = _audience(db, report, edition)
    return can_read(
        db,
        user,
        scope_id=scope_id,
        classification=classification,
        owner_id=report.owner_id,
        object_type="report",
        object_id=report.id,
    )


def _can_read_report_scope(db: DBSession, user, report: Report) -> bool:
    return can_read(
        db,
        user,
        scope_id=report.scope_id,
        classification=report.classification,
        owner_id=report.owner_id,
        object_type="report",
        object_id=report.id,
    )


def _safe_edition_payload(db: DBSession, user, report: Report, edition: ReportEdition) -> dict:
    data = edition_dict(db, edition)
    merged_id = edition.merged_into_edition_id
    if merged_id:
        target = db.get(ReportEdition, merged_id)
        if target is None or not _can_read_edition(db, user, report, target):
            data["mergedIntoEditionId"] = None
    return data


def _readable_editions(db: DBSession, user, report: Report) -> List[ReportEdition]:
    editions = db.scalars(
        select(ReportEdition).where(ReportEdition.report_id == report.id).order_by(ReportEdition.rev.desc())
    ).all()
    return [edition for edition in editions if _can_read_edition(db, user, report, edition)]


def _safe_report_payload(
    db: DBSession,
    user,
    report: Report,
    *,
    include_editions: bool = True,
    preferred_edition: Optional[ReportEdition] = None,
) -> dict:
    """Serialize a report with every edition filtered by the caller's current rights."""
    data = report_dict(db, report, include_editions=False)
    current = db.get(ReportEdition, report.current_edition_id) if report.current_edition_id else None
    current_readable = current is not None and _can_read_edition(db, user, report, current)
    data["currentEdition"] = _safe_edition_payload(db, user, report, current) if current_readable else None
    if current is not None and not current_readable:
        data["currentEditionId"] = None
        readable = _readable_editions(db, user, report)
        fallback = None
        if preferred_edition is not None and any(edition.id == preferred_edition.id for edition in readable):
            fallback = preferred_edition
        elif readable:
            fallback = readable[0]
        if fallback is not None:
            audience_scope_id, audience_classification = _audience(db, report, fallback)
            data["title"] = fallback.title
            data["status"] = fallback.status
            data["scopeId"] = audience_scope_id
            data["classification"] = audience_classification
            data["updatedAt"] = iso(fallback.updated_at)
            data["cutoff"] = None
        else:
            data["title"] = None
            data["status"] = None
            data["scopeId"] = None
            data["classification"] = None
            data["updatedAt"] = None
            data["cutoff"] = None
    if include_editions:
        data["editions"] = [
            _safe_edition_payload(db, user, report, edition)
            for edition in _readable_editions(db, user, report)
        ]
    return data


def _can_view_report(db: DBSession, user, report: Report) -> bool:
    edition = db.get(ReportEdition, report.current_edition_id) if report.current_edition_id else None
    if edition is not None:
        return _can_read_edition(db, user, report, edition)
    return can_read(db, user, scope_id=report.scope_id, classification=report.classification, owner_id=report.owner_id, object_type="report", object_id=report.id)


def _can_access_report_for_plan(db: DBSession, user, report: Report) -> bool:
    if not _can_read_report_scope(db, user, report):
        return False
    current = db.get(ReportEdition, report.current_edition_id) if report.current_edition_id else None
    if current is not None:
        return _can_read_edition(db, user, report, current)
    return _can_view_report(db, user, report)


def _can_edit_report(db: DBSession, user, report: Report) -> bool:
    if not can_read(db, user, scope_id=report.scope_id, classification=report.classification, owner_id=report.owner_id, object_type="report", object_id=report.id):
        return False
    return report.owner_id == user.id or has_scope_lead_role(db, user, report.scope_id)


def _get_report_or_404(db: DBSession, report_id: str) -> Report:
    return found_or_404(db.get(Report, report_id))


def _get_edition_for_report(db: DBSession, report: Report, edition_id: Optional[str]) -> ReportEdition:
    if edition_id:
        edition = db.get(ReportEdition, edition_id)
        if edition is None or edition.report_id != report.id:
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        return edition
    edition = db.get(ReportEdition, report.current_edition_id) if report.current_edition_id else None
    if edition is None:
        raise ApiError(404, "NOT_FOUND", "报告版本不存在。")
    return edition


def _validate_audience(db: DBSession, user, report: Report, scope_id: Optional[str], classification: Optional[str]) -> Tuple[str, str]:
    scope_id = scope_id or report.scope_id
    scope = db.get(Scope, scope_id)
    if scope is None:
        raise validation_error("audienceScopeId", "目标受众范围不存在。", "invalid")
    classification = classification or report.classification
    if classification not in ("internal", "restricted"):
        raise validation_error("audienceClassification", "audienceClassification 必须是 internal 或 restricted。", "invalid")
    if not can_read(db, user, scope_id=scope_id, classification=classification):
        raise ApiError(403, "FORBIDDEN", "不能在无法读取的范围/密级发布报告。")
    return scope_id, classification


def _normalize_sections(value: Any) -> List[dict]:
    if not isinstance(value, list):
        raise validation_error("sections", "sections 必须是数组。", "type_error")
    if len(value) > 100:
        raise validation_error("sections", "sections 最多 100 个章节。", "too_many")
    out = []
    for idx, item in enumerate(value):
        if not isinstance(item, dict):
            raise validation_error("sections", "每个章节必须是对象。", "type_error")
        cleaned = dict(item)
        key = item.get("key")
        if key is None or (isinstance(key, str) and not key.strip()):
            key = f"section-{idx + 1}"
        title = item.get("title")
        if title is None or (isinstance(title, str) and not title.strip()):
            title = f"章节 {idx + 1}"
        if "body" not in item:
            body = item.get("content") if item.get("content") is not None else item.get("text")
            if body is None:
                body = ""
        else:
            body = item.get("body")
        if not isinstance(key, str) or not isinstance(title, str) or not isinstance(body, str):
            raise validation_error("sections", "章节标题与正文必须是字符串。", "type_error")
        if len(key) > 100:
            raise validation_error("sections", "章节 key 过长。", "too_long")
        if len(title) > 500:
            raise validation_error("sections", "章节标题过长。", "too_long")
        if len(body) > 100000:
            raise validation_error("sections", "单个章节正文过长。", "too_long")
        cleaned["key"] = key
        cleaned["title"] = title
        cleaned["body"] = body
        out.append(cleaned)
    return out


def _apply_edition_fields(db: DBSession, user, report: Report, edition: ReportEdition, data: dict) -> List[str]:
    changed: List[str] = []
    if "title" in data:
        edition.title = require_text(data, "title", "报告标题", 500)
        report.title = edition.title
        changed.append("title")
    if "sections" in data:
        edition.sections = _normalize_sections(data["sections"])
        changed.append("sections")
    if "inputRefs" in data or "input_refs" in data:
        refs_in = pick(data, "inputRefs", "input_refs") or []
        edition.input_refs = resolve_refs(db, refs_in, user, require_readable=True)
        changed.append("inputRefs")
    if "audienceScopeId" in data or "audience_scope_id" in data or "audienceClassification" in data or "audience_classification" in data:
        scope_id, classification = _validate_audience(
            db, user, report,
            pick(data, "audienceScopeId", "audience_scope_id") or (edition.audience_scope_id or report.scope_id),
            pick(data, "audienceClassification", "audience_classification") or (edition.audience_classification or report.classification),
        )
        edition.audience_scope_id = scope_id
        edition.audience_classification = classification
        changed.append("audience")
    if "kind" in data:
        report.kind = require_text(data, "kind", "报告类型", 20)
        changed.append("kind")
    return changed


@router.get("/reports/templates")
@router.get("/templates")
def list_templates(request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    visible = visible_scope_ids(db, user)
    templates = [t for t in db.scalars(select(ReportTemplate).order_by(ReportTemplate.created_at.asc())).all() if t.scope_id in visible]
    return wrap({"items": [_template_dict(t) for t in templates], "total": len(templates)}, request)


@router.post("/reports/templates")
@router.post("/templates")
def create_template(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    name = require_text(data, "name", "模板名称", 120)
    raw_kind = data.get("kind")
    if raw_kind is None or (isinstance(raw_kind, str) and not raw_kind.strip()):
        kind = "weekly"
    else:
        kind = require_text(data, "kind", "模板类型", 20)
    raw_sections = data.get("sections")
    sections = copy.deepcopy(DEFAULT_TEMPLATE_SECTIONS) if raw_sections is None else _normalize_template_sections(raw_sections)
    scope_id = pick(data, "scopeId", "scope_id")
    if scope_id:
        scope_id = str(scope_id)
        if db.get(Scope, scope_id) is None:
            raise validation_error("scopeId", "范围不存在。", "invalid")
        if not _can_manage_templates(db, user, scope_id):
            raise ApiError(403, "FORBIDDEN", "需要管理员或该范围的模板管理权限。")
    else:
        ordered_scopes = db.scalars(select(Scope).order_by(Scope.created_at.asc())).all()
        candidates = [s.id for s in ordered_scopes if _can_manage_templates(db, user, s.id)]
        if not candidates:
            raise ApiError(403, "FORBIDDEN", "需要管理员或该范围的模板管理权限。")
        scope_id = candidates[0]
        if "admin" in (user.roles or []):
            company = next((s.id for s in ordered_scopes if s.kind == "company"), None)
            if company:
                scope_id = company

    def handler():
        template = ReportTemplate(name=name, kind=kind, sections=sections, scope_id=scope_id)
        db.add(template)
        db.flush()
        audit_event(
            db, request, user, "report.template.create", "report_template", template.id,
            scope_id=scope_id, diff={"name": name, "kind": kind, "sectionCount": len(sections)},
        )
        db.commit()
        return wrap(_template_dict(template), request), 201

    return idempotent(db, user, request, "report.template.create", data, handler)


@router.patch("/reports/templates/{template_id}")
@router.patch("/templates/{template_id}")
def update_template(
    template_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    template = db.get(ReportTemplate, template_id)
    if template is None:
        raise ApiError(404, "NOT_FOUND", "报告模板不存在。")
    is_admin = "admin" in (user.roles or [])
    if not is_admin and template.scope_id not in visible_scope_ids(db, user):
        raise ApiError(404, "NOT_FOUND", "报告模板不存在。")
    if not _can_manage_templates(db, user, template.scope_id):
        raise ApiError(403, "FORBIDDEN", "需要管理员或该范围的模板管理权限。")
    fields = [key for key in ("name", "kind", "sections") if key in data]
    if not fields:
        raise validation_error("body", "没有可更新的字段。", "empty")
    new_name = require_text(data, "name", "模板名称", 120) if "name" in data else None
    new_kind = require_text(data, "kind", "模板类型", 20) if "kind" in data else None
    new_sections = _normalize_template_sections(data["sections"]) if "sections" in data else None

    def handler():
        changed = []
        if new_name is not None:
            template.name = new_name
            changed.append("name")
        if new_kind is not None:
            template.kind = new_kind
            changed.append("kind")
        if new_sections is not None:
            template.sections = new_sections
            changed.append("sections")
        audit_event(
            db, request, user, "report.template.update", "report_template", template.id,
            scope_id=template.scope_id,
            diff={
                "fields": changed, "name": template.name, "kind": template.kind,
                "sectionCount": len(template.sections or []),
            },
        )
        db.commit()
        return wrap(_template_dict(template), request), 200

    return idempotent(db, user, request, f"report.template.update:{template.id}", data, handler)


@router.delete("/reports/templates/{template_id}")
@router.delete("/templates/{template_id}")
def delete_template(
    template_id: str,
    request: Request,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    template = db.get(ReportTemplate, template_id)
    if template is None:
        raise ApiError(404, "NOT_FOUND", "报告模板不存在。")
    is_admin = "admin" in (user.roles or [])
    if not is_admin and template.scope_id not in visible_scope_ids(db, user):
        raise ApiError(404, "NOT_FOUND", "报告模板不存在。")
    if not _can_manage_templates(db, user, template.scope_id):
        raise ApiError(403, "FORBIDDEN", "需要管理员或该范围的模板管理权限。")
    in_use = int(db.scalar(select(func.count(Report.id)).where(Report.template_id == template.id)) or 0)
    if in_use > 0:
        raise ApiError(409, "TEMPLATE_IN_USE", "模板正被报告引用，无法删除。")
    scope_id = template.scope_id
    name = template.name
    kind = template.kind
    db.delete(template)
    audit_event(
        db, request, user, "report.template.delete", "report_template", template_id,
        scope_id=scope_id, diff={"name": name, "kind": kind},
    )
    db.commit()
    return wrap({"id": template_id, "deleted": True}, request)


@router.get("/reports")
def list_reports(
    request: Request,
    scopeId: Optional[str] = None,
    status: Optional[str] = None,
    kind: Optional[str] = None,
    limit: int = 50,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    limit_value = limit_param(limit, default=50)
    rows = list(db.scalars(select(Report).order_by(Report.updated_at.desc())).all())
    visible = []
    for report in rows:
        if not _can_view_report(db, user, report) and not _readable_editions(db, user, report):
            continue
        visible.append(report)
    items = []
    for report in visible:
        d = _safe_report_payload(db, user, report, include_editions=False)
        if scopeId and d.get("scopeId") != scopeId:
            continue
        if status and d.get("status") != status:
            continue
        if kind and d.get("kind") != kind:
            continue
        edition = db.get(ReportEdition, report.current_edition_id) if report.current_edition_id else None
        edition_readable = edition is not None and _can_read_edition(db, user, report, edition)
        d["canEdit"] = _can_edit_report(db, user, report) and edition_readable and edition.status in ("draft", "rejected")
        d["canReview"] = (
            edition_readable
            and edition.author_id != user.id
            and has_review_role(
                db,
                user,
                report.scope_id,
                classification=report.classification,
                owner_id=report.owner_id,
                object_type="report",
                object_id=report.id,
            )
        )
        items.append(d)
    return wrap({"items": items[:limit_value], "total": len(items)}, request)


@router.post("/reports")
def create_report(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    title = require_text(data, "title", "报告标题", 500)
    scope_id = pick(data, "scopeId", "scope_id")
    if not scope_id:
        from ..policy import user_memberships

        for m in user_memberships(db, user.id):
            if can_action(db, user, m.scope_id, "report:draft"):
                scope_id = m.scope_id
                break
        if not scope_id and "admin" in (user.roles or []):
            scope_id = "company"
    if not scope_id:
        raise validation_error("scopeId", "请选择报告所属范围。", "required")
    scope = db.get(Scope, scope_id)
    if scope is None:
        raise validation_error("scopeId", "范围不存在。", "invalid")
    if not (can_action(db, user, scope_id, "report:draft") or "admin" in (user.roles or [])):
        raise ApiError(403, "FORBIDDEN", "需要报告草稿权限。")
    classification = data.get("classification") or ("restricted" if scope.kind == "project" else "internal")
    if classification not in ("internal", "restricted"):
        raise validation_error("classification", "classification 无效。", "invalid")
    if not can_read(db, user, scope_id=scope_id, classification=classification):
        raise ApiError(403, "FORBIDDEN", "无权在该范围创建该密级的报告。")
    template = None
    if data.get("templateId") or data.get("template_id"):
        template = db.get(ReportTemplate, str(pick(data, "templateId", "template_id")))
        if template is None:
            raise ApiError(404, "NOT_FOUND", "报告模板不存在。")
        if template.scope_id not in visible_scope_ids(db, user):
            raise ApiError(404, "NOT_FOUND", "报告模板不存在。")
    sections = data.get("sections")
    if sections is None:
        base_sections = template.sections if template is not None and template.sections else DEFAULT_SECTIONS
        sections = []
        for base in base_sections:
            item = dict(base)
            item.setdefault("body", "")
            sections.append(item)
    sections = _normalize_sections(sections)
    input_refs = resolve_refs(db, pick(data, "inputRefs", "input_refs") or [], user, require_readable=True)
    aud_scope_id, aud_class = _validate_audience(
        db, user,
        type("TempReport", (), {"scope_id": scope_id, "classification": classification})(),
        pick(data, "audienceScopeId", "audience_scope_id") or scope_id,
        pick(data, "audienceClassification", "audience_classification") or classification,
    )
    kind = str(data.get("kind") or (template.kind if template else "weekly"))

    def handler():
        report = Report(
            title=title, kind=kind, scope_id=scope_id, classification=classification, owner_id=user.id,
            template_id=template.id if template else None, status="draft", cutoff=utcnow(),
        )
        db.add(report)
        db.flush()
        edition = ReportEdition(
            report_id=report.id, rev=1, title=title, sections=sections, input_refs=input_refs,
            status="draft", author_id=user.id, approver_id=None, audience_scope_id=aud_scope_id,
            audience_classification=aud_class, version=1,
        )
        db.add(edition)
        db.flush()
        report.current_edition_id = edition.id
        audit_event(
            db, request, user, "report.create", "report", report.id, scope_id=scope_id,
            diff={"editionId": edition.id, "rev": 1, "kind": kind, "inputRefCount": len(input_refs), "audienceScopeId": aud_scope_id, "audienceClassification": aud_class},
        )
        db.commit()
        return wrap(_safe_report_payload(db, user, report), request), 201

    return idempotent(db, user, request, "report.create", data, handler)


@router.get("/reports/{report_id}")
def get_report(
    report_id: str,
    request: Request,
    editionId: Optional[str] = None,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    report = _get_report_or_404(db, report_id)
    current = db.get(ReportEdition, report.current_edition_id) if report.current_edition_id else None
    requested_edition = None
    if editionId:
        requested_edition = _get_edition_for_report(db, report, editionId)
        if not _can_read_edition(db, user, report, requested_edition):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    elif current is None:
        if not _can_read_report_scope(db, user, report):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    elif not _can_read_edition(db, user, report, current):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    data = _safe_report_payload(db, user, report, include_editions=True, preferred_edition=requested_edition)
    current_readable = current is not None and _can_read_edition(db, user, report, current)
    data["canEdit"] = (
        current_readable
        and _can_edit_report(db, user, report)
        and current.status in ("draft", "rejected")
    )
    data["canReview"] = (
        current_readable
        and current.author_id != user.id
        and has_review_role(
            db,
            user,
            report.scope_id,
            classification=report.classification,
            owner_id=report.owner_id,
            object_type="report",
            object_id=report.id,
        )
    )
    if current is not None:
        data["visibility"] = (
            {
                "scopeId": current.audience_scope_id or report.scope_id,
                "classification": current.audience_classification or report.classification,
                "status": current.status,
            }
            if current_readable
            else None
        )
    else:
        data["visibility"] = {
            "scopeId": report.scope_id,
            "classification": report.classification,
            "status": report.status,
        }
    if requested_edition is not None:
        merged_target = (
            db.get(ReportEdition, requested_edition.merged_into_edition_id)
            if requested_edition.merged_into_edition_id
            else None
        )
        merged_readable = bool(
            merged_target is not None and _can_read_edition(db, user, report, merged_target)
        )
        data["requestedEdition"] = {
            "id": requested_edition.id, "rev": requested_edition.rev, "status": requested_edition.status,
            "mergedIntoEditionId": requested_edition.merged_into_edition_id if merged_readable else None,
            "audienceScopeId": requested_edition.audience_scope_id,
            "audienceClassification": requested_edition.audience_classification,
        }
        if merged_readable and merged_target is not None:
            data["redirectedToEditionId"] = merged_target.id
            data["supersededNotice"] = f"版本 v{requested_edition.rev} 已被更正；当前有效版本为 v{merged_target.rev}。"
        elif requested_edition.merged_into_edition_id:
            data["supersededNotice"] = "该版本已被后续版本取代；后续版本当前不可见。"
    return wrap(data, request)


@router.patch("/reports/{report_id}")
def patch_report(
    report_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    report = _get_report_or_404(db, report_id)
    if not _can_edit_report(db, user, report):
        if not _can_read_report_scope(db, user, report):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        raise ApiError(403, "FORBIDDEN", "只有报告作者/所有者或团队负责人可以修改草稿。")
    edition = _get_edition_for_report(db, report, pick(data, "editionId", "edition_id"))
    if not _can_read_edition(db, user, report, edition):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if edition.id != report.current_edition_id:
        raise ApiError(409, "REPORT_NOT_EDITABLE", "只能修改当前版本。")
    if edition.status not in ("draft", "rejected"):
        raise ApiError(409, "REPORT_NOT_EDITABLE", "已提交或已发布的报告不可直接编辑，请使用更正生成新版本。")
    expected = pick(data, "expectedVersion", "expected_version", "version")
    if expected is not None and int(expected) != int(edition.version):
        raise ApiError(409, "VERSION_CONFLICT", "报告草稿已被其他人修改，请刷新后重试。", currentVersion=edition.version)

    def handler():
        changed = _apply_edition_fields(db, user, report, edition, data)
        if not changed:
            raise validation_error("body", "没有可更新的字段。", "empty")
        edition.version = int(edition.version or 0) + 1
        if edition.status == "rejected":
            edition.status = "draft"
            report.status = "draft"
        report.updated_at = utcnow()
        audit_event(db, request, user, "report.update", "report_edition", edition.id, scope_id=report.scope_id, diff={"fields": changed, "version": edition.version, "rev": edition.rev})
        db.commit()
        return wrap(_safe_report_payload(db, user, report), request), 200

    return idempotent(db, user, request, f"report.update:{report.id}", data, handler)


def _notify_reviewers(db: DBSession, report: Report, edition: ReportEdition, author, reason_text: str = "") -> int:
    count = 0
    candidates = reviewers_for_scope(
        db,
        report.scope_id,
        exclude_user_id=author.id,
        classification=max(
            (report.classification, edition.audience_classification or report.classification),
            key=lambda value: {"internal": 0, "restricted": 1}.get(value, 1),
        ),
        owner_id=report.owner_id,
        object_type="report",
        object_id=report.id,
    )
    for reviewer in candidates:
        if not _can_read_edition(db, reviewer, report, edition):
            continue
        notify_user(
            db, reviewer.id, kind="todo", title=f"待审核报告：{edition.title}"[:500],
            body=reason_text or "报告已提交审核，请检查受众可见性与引用。",
            dedupe_key=f"report-review:{edition.id}:{reviewer.id}:v{edition.version}",
            reason={"reportId": report.id, "editionId": edition.id, "objectType": "report", "objectId": report.id},
        )
        count += 1
    return count


def _audit_action(db: DBSession, request: Request, user, report: Report, edition: ReportEdition, action: str, extra: Optional[dict] = None) -> None:
    diff = {
        "action": action, "reportId": report.id, "editionId": edition.id, "rev": edition.rev,
        "status": edition.status, "reportStatus": report.status, "version": edition.version,
        "audienceScopeId": edition.audience_scope_id, "audienceClassification": edition.audience_classification,
    }
    if extra:
        diff.update(extra)
    audit_event(db, request, user, f"report.{action}", "report_edition", edition.id, scope_id=report.scope_id, diff=diff)


@router.post("/reports/{report_id}/actions")
def report_action(
    report_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    report = _get_report_or_404(db, report_id)
    action = str(data.get("action") or "").strip().lower()
    if action not in ("submit", "approve", "reject", "publish", "withdraw", "correct"):
        raise validation_error("action", "action 必须是 submit、approve、reject、publish、withdraw 或 correct。", "invalid")
    edition = _get_edition_for_report(db, report, pick(data, "editionId", "edition_id"))
    if edition.id != report.current_edition_id and action != "correct":
        raise ApiError(409, "REPORT_NOT_EDITABLE", "只能对当前版本执行该操作。")
    if not _can_read_report_scope(db, user, report) or not _can_read_edition(db, user, report, edition):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    is_author = edition.author_id == user.id or report.owner_id == user.id
    can_review = has_review_role(
        db,
        user,
        report.scope_id,
        classification=report.classification,
        owner_id=report.owner_id,
        object_type="report",
        object_id=report.id,
    )
    reason = str(data.get("reason") or "").strip()

    def require_reviewer():
        if user.id == edition.author_id:
            raise ApiError(403, "SELF_REVIEW", "作者不能审核或发布自己提交的报告，请由其他审核人处理。")
        if not can_review:
            raise ApiError(403, "FORBIDDEN", "需要该范围的审核人或团队负责人权限。")
        if not can_read(db, user, scope_id=edition.audience_scope_id or report.scope_id, classification=edition.audience_classification or report.classification):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")

    def handler():
        nonlocal edition, report
        extra: dict = {}
        if action == "submit":
            if not is_author:
                raise ApiError(403, "FORBIDDEN", "只有报告作者或所有者可以提交审核。")
            if edition.status not in ("draft", "rejected"):
                raise ApiError(409, "INVALID_STATE", "只有草稿或被退回的报告可以提交审核。")
            changed = _apply_edition_fields(db, user, report, edition, data)
            if not edition.sections:
                raise validation_error("sections", "报告至少需要一个章节。", "required")
            edition.status = "in_review"
            edition.approver_id = None
            edition.decision_reason = None
            edition.version = int(edition.version or 0) + 1
            report.status = "in_review"
            report.updated_at = utcnow()
            notified = _notify_reviewers(db, report, edition, user)
            extra = {"changedFields": changed, "reviewerNotified": notified}
            _audit_action(db, request, user, report, edition, action, extra)
            db.commit()
        elif action == "approve":
            if edition.id != report.current_edition_id:
                raise ApiError(409, "INVALID_STATE", "只能审核当前版本。")
            require_reviewer()
            if edition.status != "in_review":
                raise ApiError(409, "INVALID_STATE", "只有待审核报告可以批准。")
            edition.approver_id = user.id
            edition.decision_reason = reason or "审核通过"
            edition.version = int(edition.version or 0) + 1
            report.status = "in_review"
            report.updated_at = utcnow()
            if edition.author_id != user.id:
                notify_user(
                    db, edition.author_id, kind="update", title=f"报告已通过审核：{edition.title}"[:500],
                    body="审核人已批准，可由审核人/团队负责人发布（作者不能审批自己的报告）。",
                    dedupe_key=f"report-approved:{edition.id}:v{edition.version}",
                    reason={"reportId": report.id, "editionId": edition.id, "objectType": "report", "objectId": report.id},
                )
            extra = {"approverId": user.id, "approved": True}
            _audit_action(db, request, user, report, edition, action, extra)
            db.commit()
        elif action == "reject":
            require_reviewer()
            if edition.status != "in_review":
                raise ApiError(409, "INVALID_STATE", "只有待审核报告可以退回。")
            if not reason:
                raise validation_error("reason", "退回报告必须填写理由。", "required")
            edition.status = "rejected"
            edition.approver_id = user.id
            edition.decision_reason = reason
            edition.version = int(edition.version or 0) + 1
            report.status = "rejected"
            report.updated_at = utcnow()
            if edition.author_id != user.id:
                notify_user(
                    db, edition.author_id, kind="todo", title=f"报告被退回：{edition.title}"[:500],
                    body=reason[:500], dedupe_key=f"report-rejected:{edition.id}:v{edition.version}",
                    reason={"reportId": report.id, "editionId": edition.id, "objectType": "report", "objectId": report.id},
                )
            extra = {"rejectReasonWritten": True}
            _audit_action(db, request, user, report, edition, action, extra)
            db.commit()
        elif action == "publish":
            require_reviewer()
            if edition.status != "in_review":
                raise ApiError(409, "INVALID_STATE", "只有待审核报告可以发布。")
            aud_scope_id, aud_class = _validate_audience(
                db, user, report,
                pick(data, "audienceScopeId", "audience_scope_id") or (edition.audience_scope_id or report.scope_id),
                pick(data, "audienceClassification", "audience_classification") or (edition.audience_classification or report.classification),
            )
            refs = normalize_refs(edition.input_refs or [])
            failures = check_refs_audience(db, refs, aud_scope_id, aud_class)
            if failures:
                # Nothing has been committed yet; the edition stays in_review.
                raise ApiError(
                    422, "AUDIENCE_SCOPE_VIOLATION",
                    "报告包含目标受众不可读的引用，请移除受限材料后重试；未发布。",
                    [{"field": "inputRefs", "message": f"{f.get('type')}:{f.get('id')} {f.get('reason', '对受众不可读')}", "code": "audience_scope"} for f in failures],
                    unreadableRefs=failures,
                )
            edition.audience_scope_id = aud_scope_id
            edition.audience_classification = aud_class
            now = utcnow()
            scope = db.get(Scope, aud_scope_id)
            edition.status = "published"
            if not edition.approver_id:
                edition.approver_id = user.id
            if edition.approver_id == edition.author_id:
                raise ApiError(403, "SELF_REVIEW", "作者不能作为自己报告的审批人。")
            edition.published_at = now
            edition.merged_into_edition_id = None
            edition.decision_reason = None
            edition.watermark = f"{scope.name if scope else aud_scope_id}/{aud_class}/v{edition.rev}/{now.isoformat()}/{user.email}"
            edition.version = int(edition.version or 0) + 1
            report.status = "published"
            report.current_edition_id = edition.id
            report.updated_at = now
            _audit_action(db, request, user, report, edition, action, {"publishedAt": now.isoformat(), "watermarkIssued": True})
            db.commit()
        elif action == "withdraw":
            require_reviewer()
            if edition.status != "published":
                raise ApiError(409, "INVALID_STATE", "只有已发布报告可以撤回。")
            now = utcnow()
            edition.status = "withdrawn"
            edition.version = int(edition.version or 0) + 1
            report.status = "withdrawn"
            report.updated_at = now
            extra = {"withdrawnAt": now.isoformat()}
            _audit_action(db, request, user, report, edition, action, extra)
            db.commit()
        elif action == "correct":
            if edition.status != "published":
                raise ApiError(409, "INVALID_STATE", "只有已发布报告可以更正并生成新草稿。")
            if not (is_author or can_review):
                raise ApiError(403, "FORBIDDEN", "只有作者、审核人或团队负责人可以更正报告。")
            max_rev = int(db.scalar(select(func.max(ReportEdition.rev)).where(ReportEdition.report_id == report.id)) or edition.rev)
            new_edition = ReportEdition(
                report_id=report.id, rev=max_rev + 1, title=edition.title,
                sections=copy.deepcopy(edition.sections or []), input_refs=copy.deepcopy(edition.input_refs or []),
                status="draft", author_id=user.id, approver_id=None,
                audience_scope_id=edition.audience_scope_id, audience_classification=edition.audience_classification,
                decision_reason=None, version=1,
            )
            db.add(new_edition)
            db.flush()
            # The old published edition is immutable: overrides only apply to the new draft.
            changed = _apply_edition_fields(db, user, report, new_edition, data)
            old_edition_id = edition.id
            edition.status = "superseded"
            edition.merged_into_edition_id = new_edition.id
            edition.version = int(edition.version or 0) + 1
            report.current_edition_id = new_edition.id
            report.status = "draft"
            report.cutoff = utcnow()
            report.updated_at = utcnow()
            reopened = reopen_tasks_for_refs(db, (edition.input_refs or []) + (new_edition.input_refs or []), user.id, reason or "报告更正，需复核受影响任务。")
            candidates = reviewers_for_scope(
                db,
                report.scope_id,
                exclude_user_id=user.id,
                classification=max(
                    (report.classification, new_edition.audience_classification or report.classification),
                    key=lambda value: {"internal": 0, "restricted": 1}.get(value, 1),
                ),
                owner_id=report.owner_id,
                object_type="report",
                object_id=report.id,
            )
            for reviewer in candidates:
                if not _can_read_edition(db, reviewer, report, new_edition):
                    continue
                notify_user(
                    db, reviewer.id, kind="todo", title=f"报告更正草稿待审：{new_edition.title}"[:500],
                    body="已生成保留旧版的新草稿，请重新审核后再发布。",
                    dedupe_key=f"report-correction:{new_edition.id}:{reviewer.id}",
                    reason={"reportId": report.id, "editionId": new_edition.id, "objectType": "report", "objectId": report.id},
                )
            extra = {
                "previousEditionId": old_edition_id, "previousEditionStatus": "superseded",
                "newEditionId": new_edition.id, "newRev": new_edition.rev,
                "changedFields": changed, "reopenedTasks": len(reopened),
            }
            _audit_action(db, request, user, report, new_edition, action, extra)
            db.commit()
            out = _safe_report_payload(db, user, report)
            out.update({"action": action, "previousEditionStatus": "superseded", "previousEditionId": old_edition_id, "newEditionId": new_edition.id, "reopenedTasks": len(reopened)})
            return wrap(out, request), 200
        out = _safe_report_payload(db, user, report)
        out["action"] = action
        out.update(extra)
        return wrap(out, request), 200

    return idempotent(db, user, request, f"report.action:{report.id}", data, handler)


# ---------------------------------------------------------------------------
# Report schedules
# ---------------------------------------------------------------------------


def _schedule_dict(schedule: ReportSchedule, report: Optional[Report] = None) -> dict:
    return {
        "id": schedule.id, "reportId": schedule.report_id, "cadence": schedule.cadence, "timezone": schedule.timezone,
        "windowKey": schedule.window_key, "nextRunAt": iso(schedule.next_run_at), "lastRunAt": iso(schedule.last_run_at),
        "enabled": schedule.enabled, "scopeId": schedule.scope_id, "createdAt": iso(schedule.created_at), "updatedAt": iso(schedule.updated_at),
        "reportTitle": report.title if report is not None else None,
    }


def _next_run(now: datetime, cadence: str, tz_name: str, explicit: Optional[datetime]) -> datetime:
    if explicit is not None:
        return explicit
    delta = {"daily": timedelta(days=1), "weekly": timedelta(days=7), "monthly": timedelta(days=30)}[cadence]
    return now + delta


@router.get("/schedules")
def list_schedules(request: Request, reportId: Optional[str] = None, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    if reportId:
        report = _get_report_or_404(db, reportId)
        if not _can_view_report(db, user, report):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        rows = db.scalars(select(ReportSchedule).where(ReportSchedule.report_id == report.id).order_by(ReportSchedule.created_at.desc())).all()
        items = [_schedule_dict(s, report) for s in rows]
    else:
        rows = db.scalars(select(ReportSchedule).order_by(ReportSchedule.created_at.desc())).all()
        items = []
        for schedule in rows:
            report = db.get(Report, schedule.report_id)
            if report is None or not _can_view_report(db, user, report):
                continue
            items.append(_schedule_dict(schedule, report))
    return wrap({"items": items, "total": len(items)}, request)


@router.post("/schedules")
def create_schedule(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    report_id = pick(data, "reportId", "report_id")
    if not report_id:
        raise validation_error("reportId", "reportId 不能为空。", "required")
    report = _get_report_or_404(db, str(report_id))
    if not _can_access_report_for_plan(db, user, report):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if not (
        _can_edit_report(db, user, report)
        or has_review_role(
            db,
            user,
            report.scope_id,
            classification=report.classification,
            owner_id=report.owner_id,
            object_type="report",
            object_id=report.id,
        )
    ):
        raise ApiError(403, "FORBIDDEN", "只有报告所有者、作者或团队负责人可以创建定时计划。")
    cadence = str(data.get("cadence") or "weekly")
    if cadence not in CADENCES:
        raise validation_error("cadence", "cadence 必须是 daily、weekly 或 monthly。", "invalid")
    tz_name = str(data.get("timezone") or "Asia/Shanghai")
    try:
        ZoneInfo(tz_name)
    except Exception:
        raise validation_error("timezone", "时区无效。", "invalid")
    next_run = _next_run(utcnow(), cadence, tz_name, parse_dt(pick(data, "nextRunAt", "next_run_at"), "nextRunAt"))

    def handler():
        schedule = ReportSchedule(
            report_id=report.id, cadence=cadence, timezone=tz_name, next_run_at=next_run, enabled=True, scope_id=report.scope_id,
        )
        db.add(schedule)
        db.flush()
        audit_event(db, request, user, "report.schedule.create", "report_schedule", schedule.id, scope_id=report.scope_id, diff={"reportId": report.id, "cadence": cadence, "timezone": tz_name})
        db.commit()
        return wrap(_schedule_dict(schedule, report), request), 201

    return idempotent(db, user, request, "report.schedule.create", data, handler)


def _schedule_report_for_user(db: DBSession, user, schedule: ReportSchedule) -> Report:
    report = _get_report_or_404(db, schedule.report_id)
    if schedule.scope_id != report.scope_id:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if not _can_access_report_for_plan(db, user, report):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if not (
        _can_edit_report(db, user, report)
        or has_review_role(
            db,
            user,
            report.scope_id,
            classification=report.classification,
            owner_id=report.owner_id,
            object_type="report",
            object_id=report.id,
        )
    ):
        raise ApiError(403, "FORBIDDEN", "只有报告所有者、作者或团队负责人可以管理定时计划。")
    return report


@router.patch("/schedules/{schedule_id}")
def update_schedule(
    schedule_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    schedule = found_or_404(db.get(ReportSchedule, schedule_id))
    report = _schedule_report_for_user(db, user, schedule)
    if not any(key in data for key in ("enabled", "cadence", "timezone")):
        raise validation_error("body", "没有可更新的字段。", "empty")
    new_enabled = parse_bool(data.get("enabled")) if "enabled" in data else None
    new_cadence = None
    if "cadence" in data:
        new_cadence = str(data.get("cadence") or "")
        if new_cadence not in CADENCES:
            raise validation_error("cadence", "cadence 必须是 daily、weekly 或 monthly。", "invalid")
    new_timezone = None
    if "timezone" in data:
        new_timezone = str(data.get("timezone") or "").strip()
        try:
            ZoneInfo(new_timezone)
        except Exception:
            raise validation_error("timezone", "时区无效。", "invalid")

    def handler():
        changed = []
        if new_enabled is not None:
            schedule.enabled = new_enabled
            changed.append("enabled")
        if new_cadence is not None:
            schedule.cadence = new_cadence
            changed.append("cadence")
        if new_timezone is not None:
            schedule.timezone = new_timezone
            changed.append("timezone")
        audit_event(
            db, request, user, "report.schedule.update", "report_schedule", schedule.id,
            scope_id=report.scope_id,
            diff={
                "reportId": report.id, "fields": changed, "enabled": schedule.enabled,
                "cadence": schedule.cadence, "timezone": schedule.timezone,
            },
        )
        db.commit()
        return wrap(_schedule_dict(schedule, report), request), 200

    return idempotent(db, user, request, f"report.schedule.update:{schedule.id}", data, handler)


@router.delete("/schedules/{schedule_id}")
def delete_schedule(
    schedule_id: str,
    request: Request,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    schedule = found_or_404(db.get(ReportSchedule, schedule_id))
    report = _schedule_report_for_user(db, user, schedule)
    report_id = report.id
    scope_id = report.scope_id
    db.delete(schedule)
    audit_event(
        db, request, user, "report.schedule.delete", "report_schedule", schedule_id,
        scope_id=scope_id, diff={"reportId": report_id},
    )
    db.commit()
    return wrap({"id": schedule_id, "deleted": True}, request)


@router.post("/schedules/{schedule_id}/run")
def run_schedule(
    schedule_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    schedule = found_or_404(db.get(ReportSchedule, schedule_id))
    report = _schedule_report_for_user(db, user, schedule)
    tz_name = schedule.timezone or "Asia/Shanghai"
    zone = ZoneInfo(tz_name)
    local_date_raw = data.get("localDate") or data.get("local_date")
    if local_date_raw:
        try:
            local_date = date.fromisoformat(str(local_date_raw))
        except Exception:
            raise validation_error("localDate", "localDate 必须是 YYYY-MM-DD。", "format")
    else:
        local_date = utcnow().astimezone(zone).date()
    window_key = f"{local_date.isoformat()}:{schedule.cadence}"

    def handler():
        current = db.get(ReportEdition, report.current_edition_id) if report.current_edition_id else None
        if schedule.window_key == window_key:
            return wrap({
                "schedule": _schedule_dict(schedule, report), "reportId": report.id,
                "edition": _safe_edition_payload(db, user, report, current) if current else None,
                "created": False, "deduplicated": True, "windowKey": window_key, "published": False,
            }, request), 200
        now = utcnow()
        if current is not None and current.status in ("draft", "in_review", "rejected"):
            # Never pile up multiple unpublished drafts for the same report.
            schedule.window_key = window_key
            schedule.last_run_at = now
            schedule.next_run_at = _next_run(now, schedule.cadence, tz_name, None)
            audit_event(db, request, user, "report.schedule.run", "report_schedule", schedule.id, scope_id=report.scope_id, diff={"windowKey": window_key, "created": False, "existingDraft": True, "published": False})
            db.commit()
            return wrap({
                "schedule": _schedule_dict(schedule, report), "reportId": report.id,
                "edition": _safe_edition_payload(db, user, report, current), "created": False, "deduplicated": False,
                "existingDraft": True, "windowKey": window_key, "published": False,
                "note": "已有未提交草稿，不再重复生成；未审批不会自动发布。",
            }, request), 200
        base = current
        if base is None:
            base = db.scalar(select(ReportEdition).where(ReportEdition.report_id == report.id).order_by(ReportEdition.rev.desc()).limit(1))
        if base is None:
            raise ApiError(409, "REPORT_EMPTY", "报告没有可用的基础版本。")
        if not _can_read_edition(db, user, report, base):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        max_rev = int(db.scalar(select(func.max(ReportEdition.rev)).where(ReportEdition.report_id == report.id)) or 0)
        new_edition = ReportEdition(
            report_id=report.id, rev=max_rev + 1, title=base.title,
            sections=copy.deepcopy(base.sections or DEFAULT_SECTIONS),
            input_refs=copy.deepcopy(base.input_refs or []),
            status="draft", author_id=user.id, approver_id=None,
            audience_scope_id=base.audience_scope_id or report.scope_id,
            audience_classification=base.audience_classification or report.classification,
            decision_reason=None, version=1,
        )
        db.add(new_edition)
        db.flush()
        report.current_edition_id = new_edition.id
        report.status = "draft"
        report.cutoff = now
        report.updated_at = now
        schedule.window_key = window_key
        schedule.last_run_at = now
        schedule.next_run_at = _next_run(now, schedule.cadence, tz_name, None)
        audit_event(db, request, user, "report.schedule.run", "report_schedule", schedule.id, scope_id=report.scope_id, diff={"windowKey": window_key, "created": True, "editionId": new_edition.id, "rev": new_edition.rev, "published": False})
        db.commit()
        return wrap({
            "schedule": _schedule_dict(schedule, report), "reportId": report.id, "edition": _safe_edition_payload(db, user, report, new_edition),
            "report": _safe_report_payload(db, user, report), "created": True, "deduplicated": False, "existingDraft": False,
            "windowKey": window_key, "published": False,
            "note": "已生成草稿，需经另一名审核人批准并发布，未审批不会自动发布。",
        }, request), 201

    return idempotent(db, user, request, f"report.schedule.run:{schedule.id}", data, handler)


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------


def _csv_safe(value: Any) -> str:
    text = "" if value is None else str(value)
    if text and text.lstrip()[:1] in ("=", "+", "-", "@"):
        return "'" + text
    return text


def _render_html_export(
    db: DBSession,
    report: Report,
    export: ReportExport,
    edition: ReportEdition,
    target: ReportEdition,
    target_scope_id: str,
    target_classification: str,
    scope,
    watermark: str,
    notice: Optional[str],
    operator_email: str,
) -> str:
    author = db.get(User, target.author_id) if target.author_id else None
    approver = db.get(User, target.approver_id) if target.approver_id else None
    author_label = (
        f"{author.display_name} <{author.email}>" if author is not None else (target.author_id or "")
    )
    approver_label = (
        f"{approver.display_name} <{approver.email}>" if approver is not None else (target.approver_id or "")
    )
    operator_label = operator_email or export.user_id or ""
    exported_at = iso(export.created_at) or ""
    published_at = iso(target.published_at) or ""
    scope_label = f"{scope.name if scope is not None else target_scope_id} / {target_classification}"

    def esc(value: Any) -> str:
        return html_escape("" if value is None else str(value), quote=True)

    title_html = esc(target.title)
    meta_items = [
        ("标题", target.title),
        ("版本", f"v{target.rev}（状态 {target.status}；导出版本 v{edition.rev} 原状态 {edition.status}）"),
        ("范围/密级", scope_label),
        ("作者", author_label),
        ("审批人", approver_label),
        ("操作者", operator_label),
        ("导出时间", exported_at),
        ("发布时间", published_at),
        ("水印", watermark),
    ]
    meta_rows = "".join(
        f"<tr><th>{esc(label)}</th><td>{esc(value)}</td></tr>" for label, value in meta_items
    )
    sections_html = []
    for section in target.sections or []:
        section_title = esc(section.get("title") or section.get("key") or "章节")
        raw_body = section.get("body")
        body_text = "" if raw_body is None else str(raw_body)
        body_html = esc(body_text).replace("\n", "<br>\n")
        sections_html.append(
            f'<section class="section"><h2>{section_title}</h2><div class="body">{body_html}</div></section>'
        )
    notice_html = f'<div class="notice">{esc(notice)}</div>' if notice else ""
    css = """
@page { size: A4; margin: 16mm 14mm; }
* { box-sizing: border-box; }
html { background: #ffffff; }
body { margin: 0; padding: 32px 36px 48px; color: #142338; background: #ffffff; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif; font-size: 14px; line-height: 1.7; }
.report-header { border-bottom: 2px solid #0958C7; padding-bottom: 16px; margin-bottom: 20px; }
.eyebrow { color: #526277; font-size: 12px; letter-spacing: 0.08em; margin-bottom: 6px; }
h1 { margin: 0 0 10px; font-size: 26px; line-height: 1.35; color: #142338; word-break: break-word; }
.watermark { color: #526277; font-size: 11px; line-height: 1.5; word-break: break-all; }
.notice { margin: 0 0 18px; padding: 10px 14px; border-left: 4px solid #915300; background: #fff8e8; color: #5c3a00; white-space: pre-wrap; word-break: break-word; }
table.meta { width: 100%; border-collapse: collapse; margin: 0 0 24px; font-size: 12px; }
table.meta th { width: 92px; text-align: left; vertical-align: top; padding: 6px 10px 6px 0; color: #526277; font-weight: 600; white-space: nowrap; }
table.meta td { padding: 6px 0; color: #142338; word-break: break-word; border-bottom: 1px solid #e6edf5; }
.section { margin: 0 0 22px; break-inside: avoid; }
.section h2 { margin: 0 0 8px; padding-bottom: 6px; border-bottom: 1px solid #dbe5f0; font-size: 18px; line-height: 1.4; color: #142338; }
.section .body { white-space: normal; word-break: break-word; color: #142338; }
.report-footer { margin-top: 36px; padding-top: 12px; border-top: 1px solid #dbe5f0; color: #526277; font-size: 11px; line-height: 1.5; word-break: break-all; }
@media print { body { padding: 0; } .section { break-inside: avoid; } }
"""
    document = [
        "<!doctype html>",
        '<html lang="zh-CN">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{title_html}</title>",
        f"<style>{css}</style>",
        "</head>",
        "<body>",
        '<header class="report-header">',
        '<div class="eyebrow">导出报告</div>',
        f"<h1>{title_html}</h1>",
        f'<div class="watermark">水印：{esc(watermark)}</div>',
        "</header>",
        notice_html,
        f'<table class="meta">{meta_rows}</table>',
        '<main class="sections">',
        "".join(sections_html),
        "</main>",
        f'<footer class="report-footer">水印：{esc(watermark)} · 导出时间：{esc(exported_at)}</footer>',
        "</body>",
        "</html>",
    ]
    return "\n".join(document)


def _chromium_launch_options() -> Dict[str, Any]:
    """Prefer a configured/system Chromium (needed in slim containers) then Playwright's bundle."""
    explicit = (os.environ.get("FSR_CHROMIUM_EXECUTABLE") or "").strip()
    candidates = [explicit] if explicit else [
        "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome",
    ]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return {"executable_path": candidate}
    return {}


def _render_pdf(html: str) -> bytes:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        raise ApiError(503, "PDF_RENDERER_UNAVAILABLE", "PDF 渲染器不可用，请稍后重试或改用 HTML 导出。", retryable=True) from exc
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, **_chromium_launch_options())
            try:
                page = browser.new_page()
                page.set_content(html, wait_until="load")
                pdf = page.pdf(
                    format="A4",
                    print_background=True,
                    margin={"top": "16mm", "bottom": "16mm", "left": "14mm", "right": "14mm"},
                )
            finally:
                browser.close()
    except Exception as exc:
        raise ApiError(503, "PDF_RENDERER_UNAVAILABLE", "PDF 渲染器不可用，请稍后重试或改用 HTML 导出。", retryable=True) from exc
    if not pdf or not bytes(pdf).startswith(b"%PDF-"):
        raise ApiError(503, "PDF_RENDERER_UNAVAILABLE", "PDF 渲染器不可用，请稍后重试或改用 HTML 导出。", retryable=True)
    return bytes(pdf)


def _render_export(db: DBSession, report: Report, export: ReportExport, edition: ReportEdition, target: ReportEdition, operator_email: str) -> str:
    scope_id, classification = _audience(db, report, target)
    scope = db.get(Scope, scope_id)
    created = export.created_at.replace(tzinfo=timezone.utc) if export.created_at.tzinfo is None else export.created_at
    watermark = f"{scope.name if scope else scope_id}/{classification}/v{target.rev}/{created.isoformat()}/{operator_email or export.user_id}"
    superseded = target.id != edition.id
    original_status = edition.status
    notice = None
    if superseded:
        notice = f"原导出版本 v{edition.rev} 已被更正版本 v{target.rev} 取代；以下为更正版本内容，旧版状态保留用于追溯。"
    if export.format in ("html", "pdf"):
        return _render_html_export(
            db, report, export, edition, target, scope_id, classification, scope,
            watermark, notice, operator_email,
        )
    if export.format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(["reportTitle", "version", "editionStatus", "section", "content", "watermark", "note"])
        if notice:
            writer.writerow([_csv_safe(report.title), _csv_safe(target.rev), _csv_safe(original_status), "旧版提示", _csv_safe(notice), _csv_safe(watermark), _csv_safe("superseded")])
        for section in target.sections or []:
            writer.writerow([
                _csv_safe(target.title),
                _csv_safe(target.rev),
                _csv_safe(target.status),
                _csv_safe(section.get("title") or section.get("key") or ""),
                _csv_safe(section.get("body") or ""),
                _csv_safe(watermark),
                _csv_safe("corrected_superseded" if superseded else target.status),
            ])
        return buf.getvalue()
    lines = [
        f"# {target.title}",
        "",
        f"> 水印：{watermark}",
        f"> 版本：v{target.rev}（{target.status}；导出格式版本 v{edition.rev} 原状态 {original_status}）",
        f"> 范围/密级：{scope.name if scope else scope_id} / {classification}",
    ]
    if notice:
        lines.append(f"> 旧版说明：{notice}")
    lines.append("")
    for section in target.sections or []:
        lines.append(f"## {section.get('title') or section.get('key') or '章节'}")
        lines.append("")
        lines.append(str(section.get("body") or ""))
        lines.append("")
    lines.append(f"---\n水印：{watermark}")
    return "\n".join(lines)


def _effective_export_target(db: DBSession, report: Report, edition: ReportEdition) -> ReportEdition:
    if edition.status == "superseded" and edition.merged_into_edition_id:
        corrected = db.get(ReportEdition, edition.merged_into_edition_id)
        if corrected is not None and corrected.status in ("published", "corrected", "withdrawn"):
            return corrected
        if corrected is None:
            corrected = db.get(ReportEdition, report.current_edition_id) if report.current_edition_id else None
            if corrected is not None and corrected.status in ("published", "corrected", "withdrawn"):
                return corrected
    return edition


@router.post("/exports")
def create_export(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    edition_id = pick(data, "editionId", "edition_id")
    if not edition_id:
        raise validation_error("editionId", "editionId 不能为空。", "required")
    fmt = str(data.get("format") or "markdown").lower()
    if fmt not in FORMATS:
        raise validation_error("format", "format 必须是 markdown、csv、html 或 pdf。", "invalid")
    edition = found_or_404(db.get(ReportEdition, str(edition_id)))
    report = _get_report_or_404(db, edition.report_id)
    scope_id, classification = _audience(db, report, edition)
    if not can_read(db, user, scope_id=scope_id, classification=classification, owner_id=report.owner_id, object_type="report", object_id=report.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if not (user.id in (edition.author_id, report.owner_id) or "admin" in (user.roles or [])):
        raise ApiError(403, "FORBIDDEN", "只有报告作者/所有者或管理员可以导出。")
    if edition.status not in PUBLISHED_STATES and edition.status not in ("draft", "in_review", "rejected"):
        raise ApiError(409, "INVALID_STATE", "当前版本不可导出。")

    def handler():
        now = utcnow()
        scope = db.get(Scope, scope_id)
        watermark = f"{scope.name if scope else scope_id}/{classification}/v{edition.rev}/{now.isoformat()}/{user.email}"
        filename = safe_filename(f"report-{report.id}-v{edition.rev}.{EXPORT_EXTENSIONS[fmt]}")
        export = ReportExport(
            edition_id=edition.id, format=fmt, user_id=user.id, scope_id=scope_id,
            classification=classification, watermark=watermark, filename=filename,
        )
        db.add(export)
        db.flush()
        audit_event(
            db, request, user, "report.export", "report_export", export.id, scope_id=scope_id,
            diff={"reportId": report.id, "editionId": edition.id, "rev": edition.rev, "format": fmt, "watermarkIssued": True},
        )
        db.commit()
        return wrap({**export_dict(export), "reportId": report.id, "rev": edition.rev}, request), 201

    return idempotent(db, user, request, "report.export", data, handler)


@router.get("/exports")
def list_exports(
    request: Request,
    editionId: Optional[str] = None,
    limit: int = 50,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    limit_value = limit_param(limit, default=50)
    stmt = select(ReportExport).order_by(ReportExport.created_at.desc(), ReportExport.id.desc())
    if editionId:
        stmt = stmt.where(ReportExport.edition_id == editionId)
    readable_items = []
    for export in db.scalars(stmt).all():
        edition = db.get(ReportEdition, export.edition_id)
        if edition is None:
            continue
        report = db.get(Report, edition.report_id)
        if report is None:
            continue
        target = _effective_export_target(db, report, edition)
        scope_id, classification = _audience(db, report, target)
        if not can_read(
            db,
            user,
            scope_id=scope_id,
            classification=classification,
            owner_id=report.owner_id,
            object_type="report",
            object_id=report.id,
        ):
            continue
        readable_items.append({
            "id": export.id,
            "editionId": export.edition_id,
            "format": export.format,
            "fileName": export.filename,
            "filename": export.filename,
            "watermark": export.watermark,
            "createdAt": iso(export.created_at),
            "createdById": export.user_id,
            "status": "available",
        })
    items = readable_items[:limit_value]
    return wrap({"items": items, "total": len(readable_items)}, request)


@router.get("/exports/{export_id}/download")
def download_export(export_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    export = found_or_404(db.get(ReportExport, export_id))
    edition = found_or_404(db.get(ReportEdition, export.edition_id))
    report = _get_report_or_404(db, edition.report_id)
    target = _effective_export_target(db, report, edition)
    scope_id, classification = _audience(db, report, target)
    # Re-authorize on every download using the current/corrected edition's audience scope/classification.
    if not can_read(db, user, scope_id=scope_id, classification=classification, owner_id=report.owner_id, object_type="report", object_id=report.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if not (export.user_id == user.id or target.author_id == user.id or report.owner_id == user.id or "admin" in (user.roles or [])):
        raise ApiError(403, "FORBIDDEN", "无权下载该导出文件。")
    operator = db.get(User, export.user_id)
    operator_email = operator.email if operator else ""
    content = _render_export(db, report, export, edition, target, operator_email)
    if export.format == "pdf":
        try:
            rendered = _render_pdf(content)
        except Exception as exc:
            raise ApiError(503, "PDF_RENDERER_UNAVAILABLE", "PDF 渲染器不可用，请稍后重试或改用 HTML 导出。", retryable=True) from exc
        if not isinstance(rendered, (bytes, bytearray)) or not bytes(rendered).startswith(b"%PDF-"):
            raise ApiError(503, "PDF_RENDERER_UNAVAILABLE", "PDF 渲染器不可用，请稍后重试或改用 HTML 导出。", retryable=True)
        response_content: Any = bytes(rendered)
        media_type = "application/pdf"
    elif export.format == "html":
        response_content = content.encode("utf-8")
        media_type = "text/html"
    elif export.format == "csv":
        response_content = content
        media_type = "text/csv"
    else:
        response_content = content
        media_type = "text/markdown"
    version_name = {"pdf": "pdf", "html": "html", "csv": "csv"}.get(export.format, "md")
    filename = safe_filename(export.filename or f"report-{report.id}-v{target.rev}.{version_name}")
    audit_event(
        db, request, user, "report.export_download", "report_export", export.id, scope_id=scope_id,
        diff={"reportId": report.id, "sourceEditionId": edition.id, "servedEditionId": target.id, "sourceStatus": edition.status, "servedStatus": target.status, "format": export.format},
    )
    db.commit()
    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "X-Export-Id": export.id,
        "X-Edition-Status": edition.status,
        "X-Served-Edition-Status": target.status,
        "X-Served-Edition-Rev": str(target.rev),
        "Cache-Control": "no-store",
    }
    if target.id != edition.id:
        headers["X-Superseded-By"] = target.id
    return Response(content=response_content, media_type=media_type, headers=headers)
