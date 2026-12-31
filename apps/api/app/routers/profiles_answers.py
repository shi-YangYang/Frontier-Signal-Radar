from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DBSession

from ..common import (
    audit_event,
    body_dict,
    found_or_404,
    idempotent,
    iso,
    parse_bool,
    parse_dt,
    pick,
    require_text,
    validation_error,
    wrap,
)
from ..config import get_settings
from ..db import get_db, utcnow
from ..domain import has_review_role, notify_user, readable_event_by_id
from ..models import (
    AnalysisRun,
    Answer,
    Citation,
    Evidence,
    Job,
    PostRevision,
    Profile,
    ProfileRevision,
    Scope,
    Thread,
)
from ..policy import can_action, can_read, readable_condition
from ..security import ApiError, get_current_user, require_global_role
from ..serializers import (
    job_dict,
    profile_dict,
    profile_revision_dict,
    user_dict,
)
from ..services import ai, model_gateway

router = APIRouter()


# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------


def _visible_profile(db: DBSession, user, profile_id: str) -> Profile:
    profile = found_or_404(db.get(Profile, profile_id))
    if not can_read(db, user, scope_id=profile.scope_id, classification=profile.classification, owner_id=profile.owner_id, object_type="profile", object_id=profile.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    return profile


@router.get("/profiles")
def list_profiles(
    request: Request,
    scopeId: Optional[str] = None,
    status: Optional[str] = None,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    stmt = select(Profile).where(readable_condition(Profile, db, user))
    if scopeId:
        stmt = stmt.where(Profile.scope_id == scopeId)
    if status:
        stmt = stmt.where(Profile.status == status)
    rows = db.scalars(stmt.order_by(Profile.updated_at.desc())).all()
    return wrap({"items": [profile_dict(db, p, include_revisions=False) for p in rows], "total": len(rows)}, request)


@router.post("/profiles")
def create_profile(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    name = require_text(data, "name", "画像名称", 160)
    scope_id = pick(data, "scopeId", "scope_id")
    if not scope_id:
        for sid in ("team-product", "team-engineering", "company"):
            if db.get(Scope, sid) is not None and can_action(db, user, sid, "profile:draft"):
                scope_id = sid
                break
    if not scope_id:
        raise validation_error("scopeId", "请选择画像所属范围。", "required")
    scope = db.get(Scope, scope_id)
    if scope is None:
        raise validation_error("scopeId", "范围不存在。", "invalid")
    if not (can_action(db, user, scope_id, "profile:draft") or ("admin" in (user.roles or []) and can_read(db, user, scope_id=scope_id, classification="internal"))):
        raise ApiError(403, "FORBIDDEN", "需要分析员或团队负责人权限。")
    classification = data.get("classification") or ("restricted" if scope.kind == "project" else "internal")
    if classification not in ("internal", "restricted"):
        raise validation_error("classification", "classification 无效。", "invalid")
    dependencies = data.get("dependencies") or {}
    restrictions = data.get("restrictions") or {}
    if not isinstance(dependencies, dict):
        raise validation_error("dependencies", "dependencies 必须是对象。", "type_error")
    if not isinstance(restrictions, dict):
        raise validation_error("restrictions", "restrictions 必须是对象。", "type_error")
    expiry = parse_dt(pick(data, "expiry", "expiresAt", "expires_at"), "expiry")

    def handler():
        profile = Profile(
            scope_id=scope_id,
            classification=classification,
            name=name,
            status="draft",
            owner_id=user.id,
            current_revision=1,
        )
        db.add(profile)
        db.flush()
        rev = ProfileRevision(
            profile_id=profile.id,
            rev=1,
            focus=require_text(data, "focus", "关注范围/目标", 4000),
            dependencies=dependencies,
            region=optional_text_value(data.get("region")),
            expiry=expiry,
            restrictions=restrictions,
            status="draft",
            created_by=user.id,
        )
        db.add(rev)
        db.flush()
        profile.current_revision_id = rev.id
        audit_event(db, request, user, "profile.create", "profile", profile.id, scope_id=scope_id, diff={"rev": 1, "status": "draft"})
        db.commit()
        return wrap(profile_dict(db, profile), request), 201

    return idempotent(db, user, request, "profile.create", data, handler)


def optional_text_value(value):
    if value is None:
        return None
    return str(value).strip()[:120]


@router.get("/profiles/{profile_id}")
def get_profile(profile_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    profile = _visible_profile(db, user, profile_id)
    return wrap(profile_dict(db, profile), request)


@router.post("/profiles/{profile_id}/revisions")
def create_profile_revision(
    profile_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    profile = _visible_profile(db, user, profile_id)
    if not (can_action(db, user, profile.scope_id, "profile:draft") or "admin" in (user.roles or [])):
        raise ApiError(403, "FORBIDDEN", "需要分析员或团队负责人权限。")
    revisions = list(db.scalars(select(ProfileRevision).where(ProfileRevision.profile_id == profile.id).order_by(ProfileRevision.rev.desc())).all())
    base = revisions[0] if revisions else None

    def handler():
        next_rev = (max([r.rev for r in revisions]) if revisions else 0) + 1
        dependencies = data.get("dependencies", base.dependencies if base else {})
        restrictions = data.get("restrictions", base.restrictions if base else {})
        if not isinstance(dependencies, dict) or not isinstance(restrictions, dict):
            raise validation_error("dependencies", "dependencies 与 restrictions 必须是对象。", "type_error")
        expiry = parse_dt(pick(data, "expiry", "expiresAt", "expires_at"), "expiry") if any(k in data for k in ("expiry", "expiresAt", "expires_at")) else (base.expiry if base else None)
        rev = ProfileRevision(
            profile_id=profile.id,
            rev=next_rev,
            focus=require_text(data, "focus", "关注范围/目标", 4000) if "focus" in data else (base.focus if base else ""),
            dependencies=dependencies,
            region=optional_text_value(data.get("region")) if "region" in data else (base.region if base else None),
            expiry=expiry,
            restrictions=restrictions,
            status="draft",
            created_by=user.id,
        )
        db.add(rev)
        db.flush()
        if profile.status == "draft":
            profile.current_revision = next_rev
            profile.current_revision_id = rev.id
        audit_event(db, request, user, "profile.revision.create", "profile_revision", rev.id, scope_id=profile.scope_id, diff={"profileId": profile.id, "rev": next_rev})
        db.commit()
        out = profile_dict(db, profile)
        out["createdRevision"] = profile_revision_dict(rev)
        return wrap(out, request), 201

    return idempotent(db, user, request, f"profile.revision.create:{profile.id}", data, handler)


@router.post("/profiles/{profile_id}/revisions/{rev_no}/review")
def review_profile_revision(
    profile_id: str,
    rev_no: int,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    profile = _visible_profile(db, user, profile_id)
    rev = db.scalar(select(ProfileRevision).where(ProfileRevision.profile_id == profile.id, ProfileRevision.rev == rev_no))
    if rev is None:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    decision = str(data.get("decision") or "").strip().lower()
    if decision not in ("approve", "reject", "approved", "rejected"):
        raise validation_error("decision", "decision 必须是 approve 或 reject。", "invalid")
    normalized = "approved" if decision.startswith("approve") else "rejected"
    reason = (data.get("reason") or "").strip()
    if normalized == "rejected" and not reason:
        raise validation_error("reason", "拒绝画像时必须填写理由。", "required")
    if not has_review_role(
        db,
        user,
        profile.scope_id,
        classification=profile.classification,
        owner_id=profile.owner_id,
        object_type="profile",
        object_id=profile.id,
    ):
        raise ApiError(403, "FORBIDDEN", "需要该范围的审核人或团队负责人权限。")
    if rev.created_by == user.id:
        raise ApiError(403, "SELF_REVIEW", "不能复核自己创建的画像修订。")
    if rev.status != "draft":
        raise ApiError(409, "REVISION_ALREADY_DECIDED", "该画像修订已处理，不能重复复核。")
    if normalized == "approved" and rev.expiry is not None:
        expiry = rev.expiry.replace(tzinfo=timezone.utc) if rev.expiry.tzinfo is None else rev.expiry.astimezone(timezone.utc)
        if expiry <= utcnow():
            raise ApiError(409, "PROFILE_EXPIRED", "画像修订已过期，不能生效；请更新有效期后重新提交。")

    rev.reviewed_by = user.id
    rev.review_reason = reason or "已复核"
    if normalized == "approved":
        for other in db.scalars(select(ProfileRevision).where(ProfileRevision.profile_id == profile.id, ProfileRevision.id != rev.id, ProfileRevision.status == "active")).all():
            other.status = "superseded"
        rev.status = "active"
        profile.current_revision = rev.rev
        profile.current_revision_id = rev.id
        profile.status = "active"
    else:
        rev.status = "rejected"
        active = db.scalar(select(ProfileRevision).where(ProfileRevision.profile_id == profile.id, ProfileRevision.status == "active"))
        if active is None:
            profile.status = "draft"
    notify_user(
        db,
        rev.created_by or profile.owner_id,
        kind="todo" if normalized == "rejected" else "update",
        title=("画像修订被退回：" if normalized == "rejected" else "画像修订已通过复核：") + profile.name,
        body=(reason or "修订已生效。")[:500],
        dedupe_key=f"profile-review:{rev.id}:{normalized}",
        reason={"profileId": profile.id, "rev": rev.rev, "decision": normalized},
    )
    audit_event(
        db, request, user, "profile.review", "profile_revision", rev.id, scope_id=profile.scope_id,
        diff={"profileId": profile.id, "rev": rev.rev, "decision": normalized, "reviewedBy": user.id},
    )
    db.commit()
    out = profile_dict(db, profile)
    out["decision"] = normalized
    out["reviewedRevision"] = profile_revision_dict(rev)
    return wrap(out, request)


# ---------------------------------------------------------------------------
# Answers and threads
# ---------------------------------------------------------------------------


def _safe_scope_read(db: DBSession, user, answer: Answer) -> bool:
    if answer.scope_id:
        return can_read(db, user, scope_id=answer.scope_id, classification=answer.classification, owner_id=user.id, object_type="answer", object_id=answer.id)
    return answer.user_id == user.id


def _answer_payload(db: DBSession, answer: Answer, user) -> dict:
    citations = []
    for item in answer.citations or []:
        ev = db.get(Evidence, item.get("evidenceId"))
        if ev is None or not can_read(db, user, scope_id=ev.scope_id, classification=ev.classification, object_type="evidence", object_id=ev.id):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        rev = db.get(PostRevision, ev.post_revision_id)
        citations.append({
            "evidenceId": ev.id,
            "evidenceVersion": rev.rev if rev else 1,
            "eventId": item.get("eventId"),
            "eventRevision": item.get("eventRevision"),
            "locator": item.get("locator") or ev.locator,
            "quote": item.get("quote"),
            "originFamily": item.get("originFamily") or ev.origin_family,
            "supported": True,
        })
    for basis in answer.basis or []:
        event = readable_event_by_id(db, user, basis.get("eventId"))
        if event is None:
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    degraded = answer.model == "offline-rules"
    if not degraded:
        degraded_reason = None
    else:
        cfg = model_gateway.resolve_model_config(db)
        if cfg.get("enabled"):
            degraded_reason = "模型调用失败或输出未通过校验，已降级为离线检索摘要，请以引用证据为准。"
        else:
            degraded_reason = "模型未配置或未启用，使用离线规则检索与摘要，未发起外部请求。"
    return {
        "id": answer.id,
        "threadId": answer.thread_id,
        "question": answer.question,
        "filters": answer.filters or {},
        "revision": answer.revision,
        "shortAnswer": answer.short_answer,
        "basis": answer.basis or [],
        "gaps": answer.gaps or [],
        "asOf": iso(answer.as_of),
        "citations": citations,
        "status": answer.status,
        "model": answer.model,
        "degraded": degraded,
        "degradedReason": degraded_reason,
        "scopeId": answer.scope_id,
        "classification": answer.classification,
        "createdAt": iso(answer.created_at),
    }


def _readable_answer_payload(db: DBSession, user, answer: Answer) -> Optional[dict]:
    if not _safe_scope_read(db, user, answer):
        return None
    try:
        return _answer_payload(db, answer, user)
    except ApiError:
        return None


@router.post("/answers")
def ask_answer(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    question = data.get("question")
    if not isinstance(question, str) or not question.strip():
        raise validation_error("question", "请输入问题。", "required")
    if len(question) > 4000:
        raise validation_error("question", "问题长度不能超过 4000 字符。", "too_long")
    filters = data.get("filters") or {}
    if not isinstance(filters, dict):
        raise validation_error("filters", "filters 必须是对象。", "type_error")
    evidence_ids = pick(data, "evidenceIds", "evidence_ids") or []
    if not isinstance(evidence_ids, list):
        raise validation_error("evidenceIds", "evidenceIds 必须是数组。", "type_error")
    thread_id = pick(data, "threadId", "thread_id")
    if thread_id:
        thread_row = db.get(Thread, str(thread_id))
        if thread_row is None or thread_row.user_id != user.id or thread_row.deleted_at is not None:
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    budget = ai.budget_status(db)
    if budget.get("paused"):
        raise ApiError(
            503, "MODEL_BUDGET_EXHAUSTED",
            "模型预算已用尽，智能分析已暂停；关键词检索与人工报告仍可使用。",
            retryable=True, budgetStatus=budget,
        )

    def handler():
        try:
            answer = ai.answer_question(
                db, user, question=question.strip(), thread_id=str(thread_id) if thread_id else None,
                filters=filters, evidence_ids=[str(x) for x in evidence_ids], model="offline-rules",
            )
            db.flush()
            payload_out = _answer_payload(db, answer, user)
            payload_out["budgetStatus"] = budget
            payload_out["modelRequested"] = data.get("model") or (
                answer.model if answer.model != "offline-rules" else model_gateway.resolve_model_config(db).get("model") or "offline-rules"
            )
            audit_event(
                db, request, user, "answer.create", "answer", answer.id,
                scope_id=answer.scope_id, diff={"status": answer.status, "citationCount": len(answer.citations or []), "model": answer.model, "degraded": answer.model == "offline-rules"},
            )
            db.commit()
        except PermissionError:
            db.rollback()
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        except ValueError as exc:
            db.rollback()
            raise validation_error("question", str(exc), "invalid")
        return wrap(payload_out, request), 201

    return idempotent(db, user, request, "answer.create", {**data, "question": question.strip()}, handler)


@router.get("/answers/{answer_id}")
def get_answer(answer_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    answer = db.get(Answer, answer_id)
    if answer is None or answer.user_id != user.id:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    thread = db.get(Thread, answer.thread_id)
    if thread is None or thread.user_id != user.id:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if not _safe_scope_read(db, user, answer):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    data = _answer_payload(db, answer, user)
    data["budgetStatus"] = ai.budget_status(db)
    return wrap(data, request)


@router.get("/threads")
def list_threads(request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    rows = db.scalars(
        select(Thread).where(Thread.user_id == user.id, Thread.deleted_at.is_(None)).order_by(Thread.updated_at.desc())
    ).all()
    items = []
    for thread in rows:
        answers = db.scalars(select(Answer).where(Answer.thread_id == thread.id).order_by(Answer.created_at.asc())).all()
        readable = []
        for answer in answers:
            payload = _readable_answer_payload(db, user, answer)
            if payload is not None:
                readable.append(payload)
        if not readable:
            continue
        title = (readable[0].get("question") or "研究会话")[:80]
        items.append({
            "id": thread.id,
            "title": title,
            "scopeFilter": thread.scope_filter or {},
            "answerCount": len(readable),
            "answers": [
                {"id": a["id"], "question": a["question"], "shortAnswer": a["shortAnswer"], "status": a["status"], "model": a["model"], "createdAt": a["createdAt"]}
                for a in readable
            ],
            "createdAt": iso(thread.created_at),
            "updatedAt": iso(thread.updated_at),
        })
    return wrap({"items": items, "total": len(items)}, request)


@router.get("/threads/{thread_id}")
def get_thread(thread_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    thread = db.get(Thread, thread_id)
    if thread is None or thread.user_id != user.id or thread.deleted_at is not None:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    answers = db.scalars(select(Answer).where(Answer.thread_id == thread.id).order_by(Answer.created_at.asc())).all()
    items = []
    for answer in answers:
        payload = _readable_answer_payload(db, user, answer)
        if payload is not None:
            items.append(payload)
    if not items:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    title = (items[0].get("question") or "研究会话")[:80]
    return wrap({"id": thread.id, "title": title, "scopeFilter": thread.scope_filter or {}, "answers": items, "total": len(items), "createdAt": iso(thread.created_at), "updatedAt": iso(thread.updated_at)}, request)


@router.delete("/threads/{thread_id}")
def delete_thread(thread_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    thread = db.get(Thread, thread_id)
    if thread is None or thread.user_id != user.id:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    thread.deleted_at = utcnow()
    audit_event(db, request, user, "thread.delete", "thread", thread.id, diff={"deleted": True})
    db.commit()
    return wrap({"id": thread.id, "deleted": True}, request)


# ---------------------------------------------------------------------------
# Jobs (owner / ops visibility)
# ---------------------------------------------------------------------------


def _visible_job(db: DBSession, user, job_id: str) -> Job:
    job = found_or_404(db.get(Job, job_id))
    is_ops = bool(set(user.roles or []) & {"admin", "auditor"})
    if not is_ops and job.created_by != user.id:
        if not (job.created_by is None and job.scope_id and can_read(db, user, scope_id=job.scope_id, classification="internal")):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    return job


@router.get("/jobs/{job_id}")
def get_job(job_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    job = _visible_job(db, user, job_id)
    return wrap(job_dict(job), request)


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    job = _visible_job(db, user, job_id)
    if job.status not in ("queued", "running"):
        raise ApiError(409, "JOB_NOT_CANCELLABLE", "任务已结束，不能取消。")
    job.status = "cancelled"
    job.error = "用户取消"
    job.lease_until = None
    audit_event(db, request, user, "job.cancel", "job", job.id, scope_id=job.scope_id, diff={"kind": job.kind, "status": "cancelled"})
    db.commit()
    return wrap(job_dict(job), request)
