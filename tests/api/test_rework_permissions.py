from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from app.db import utcnow
from app.models import (
    AuditLog,
    Delivery,
    InboxItem,
    Job,
    Membership,
    ObjectACL,
    Profile,
    ProfileRevision,
    Report,
    ReportEdition,
    ReportSchedule,
    Review,
    Session as SessionModel,
    Task,
    TaskHistory,
    User,
)
from app.security import token_hash

from .conftest import create_user_via_api


def test_restricted_project_reviews_are_hidden_from_admin_and_product_reviewer(
    admin, reviewer, auditor, session
):
    review = Review(
        id="rev-restricted-test",
        kind="correction",
        title="RESTRICTED_REVIEW_TITLE",
        reason="RESTRICTED_REVIEW_REASON",
        source_rev="evt-5-r1",
        before={"eventId": "evt-5", "secret": "RESTRICTED_BEFORE"},
        after={"eventId": "evt-5", "secret": "RESTRICTED_AFTER"},
        scope_id="project-eng-secret",
        classification="restricted",
        created_by="usr_eng",
        status="pending",
    )
    session.add(review)
    session.commit()

    for client in (admin, reviewer):
        listing = client.get("/api/v1/reviews", params={"kind": "correction"})
        assert listing.status_code == 200, listing.text
        assert "rev-restricted-test" not in listing.text
        for marker in ("RESTRICTED_REVIEW_TITLE", "RESTRICTED_REVIEW_REASON", "RESTRICTED_BEFORE", "RESTRICTED_AFTER"):
            assert marker not in listing.text
        detail = client.get("/api/v1/reviews/rev-restricted-test")
        assert detail.status_code == 404
        assert "RESTRICTED" not in detail.text
        decision = client.post(
            "/api/v1/reviews/rev-restricted-test/decision",
            json={"decision": "approved", "reason": "越权尝试"},
        )
        assert decision.status_code == 404
        assert "RESTRICTED" not in decision.text

    assert auditor.get("/api/v1/reviews").status_code == 403
    assert auditor.get("/api/v1/reviews/rev-restricted-test").status_code == 404
    audit = auditor.get("/api/v1/audit")
    assert audit.status_code == 200
    assert "RESTRICTED_REVIEW_REASON" not in audit.text
    session.expire_all()
    assert session.get(Review, "rev-restricted-test").status == "pending"


def _add_hidden_profile_and_report(session):
    profile = Profile(
        id="profile-hidden-rework",
        scope_id="project-eng-secret",
        classification="restricted",
        name="HIDDEN_PROFILE_NAME",
        status="draft",
        owner_id="usr_eng",
        current_revision=1,
    )
    session.add(profile)
    session.flush()
    session.add(
        ProfileRevision(
            id="profile-hidden-rework-r1",
            profile_id="profile-hidden-rework",
            rev=1,
            focus="HIDDEN_PROFILE_FOCUS",
            dependencies={},
            restrictions={},
            status="draft",
            created_by="usr_eng",
        )
    )
    report = Report(
        id="report-hidden-rework",
        title="HIDDEN_REPORT_TITLE",
        kind="weekly",
        scope_id="project-eng-secret",
        classification="restricted",
        owner_id="usr_eng",
        status="draft",
        current_edition_id="edition-hidden-rework",
    )
    session.add(report)
    session.flush()
    session.add(
        ReportEdition(
            id="edition-hidden-rework",
            report_id="report-hidden-rework",
            rev=1,
            title="HIDDEN_REPORT_TITLE",
            sections=[{"key": "summary", "title": "摘要", "body": "HIDDEN_REPORT_BODY"}],
            input_refs=[],
            status="draft",
            author_id="usr_eng",
            audience_scope_id="project-eng-secret",
            audience_classification="restricted",
            version=1,
        )
    )
    session.commit()


def test_create_review_rejects_hidden_targets_and_scope_mismatch(reviewer, analyst, session):
    _add_hidden_profile_and_report(session)
    before_count = session.scalar(select(func.count(Review.id)))

    hidden_profile = reviewer.post(
        "/api/v1/reviews",
        json={
            "kind": "profile",
            "title": "越权画像提案",
            "reason": "尝试引用受限画像",
            "after": {"profileId": "profile-hidden-rework", "rev": 1},
            "scopeId": "team-product",
        },
    )
    assert hidden_profile.status_code == 404
    assert "HIDDEN_PROFILE" not in hidden_profile.text

    hidden_report = reviewer.post(
        "/api/v1/reviews",
        json={
            "kind": "report",
            "title": "越权报告提案",
            "reason": "尝试引用受限报告",
            "after": {"reportId": "report-hidden-rework", "editionId": "edition-hidden-rework"},
            "scopeId": "team-product",
        },
    )
    assert hidden_report.status_code == 404
    assert "HIDDEN_REPORT" not in hidden_report.text

    hidden_event = reviewer.post(
        "/api/v1/reviews",
        json={
            "kind": "correction",
            "title": "越权事件提案",
            "reason": "尝试引用受限事件",
            "after": {"eventId": "evt-5"},
            "scopeId": "team-product",
        },
    )
    assert hidden_event.status_code == 404

    mismatch = reviewer.post(
        "/api/v1/reviews",
        json={
            "kind": "correction",
            "title": "范围不一致提案",
            "reason": "目标为组织事件但声明产品团队范围",
            "after": {"eventId": "evt-1"},
            "scopeId": "team-product",
        },
    )
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "VALIDATION_ERROR"
    assert any(item["code"] == "scope_mismatch" for item in mismatch.json()["error"]["fieldErrors"])

    profile = analyst.post(
        "/api/v1/profiles",
        json={"name": "团队画像提案", "scopeId": "team-product", "focus": "测试范围一致性"},
    )
    assert profile.status_code == 201
    profile_id = profile.json()["data"]["id"]
    mismatch_profile = reviewer.post(
        "/api/v1/reviews",
        json={
            "kind": "profile",
            "title": "画像范围不一致提案",
            "reason": "目标为团队画像但声明组织范围",
            "after": {"profileId": profile_id, "rev": 1},
            "scopeId": "company",
        },
    )
    assert mismatch_profile.status_code == 422
    session.expire_all()
    assert session.scalar(select(func.count(Review.id))) == before_count


def test_decide_review_reauthorizes_profile_and_report_targets(analyst, reviewer, session):
    created_profile = analyst.post(
        "/api/v1/profiles",
        json={"name": "待复核画像", "scopeId": "team-product", "focus": "提案创建后移动范围"},
    )
    assert created_profile.status_code == 201, created_profile.text
    profile_id = created_profile.json()["data"]["id"]
    profile_review = analyst.post(
        "/api/v1/reviews",
        json={
            "kind": "profile",
            "title": "画像复核提案",
            "reason": "复核画像修订",
            "after": {"profileId": profile_id, "rev": 1},
            "scopeId": "team-product",
        },
    )
    assert profile_review.status_code == 201, profile_review.text
    profile_review_id = profile_review.json()["data"]["id"]
    profile = session.get(Profile, profile_id)
    profile.scope_id = "project-eng-secret"
    profile.classification = "restricted"
    session.commit()
    blocked_profile = reviewer.post(
        f"/api/v1/reviews/{profile_review_id}/decision",
        json={"decision": "approved", "reason": "尝试跨范围生效"},
    )
    assert blocked_profile.status_code == 404
    session.expire_all()
    revision = session.scalar(
        select(ProfileRevision).where(ProfileRevision.profile_id == profile_id, ProfileRevision.rev == 1)
    )
    assert revision.status == "draft"

    created_report = analyst.post(
        "/api/v1/reports",
        json={
            "title": "待复核报告",
            "scopeId": "team-product",
            "sections": [{"key": "summary", "title": "摘要", "body": "报告正文"}],
        },
    )
    assert created_report.status_code == 201, created_report.text
    report_data = created_report.json()["data"]
    report_id = report_data["id"]
    edition_id = report_data["currentEditionId"]
    assert analyst.post(f"/api/v1/reports/{report_id}/actions", json={"action": "submit"}).status_code == 200
    report_review = analyst.post(
        "/api/v1/reviews",
        json={
            "kind": "report",
            "title": "报告复核提案",
            "reason": "复核报告版本",
            "after": {"reportId": report_id, "editionId": edition_id},
            "scopeId": "team-product",
        },
    )
    assert report_review.status_code == 201, report_review.text
    report_review_id = report_review.json()["data"]["id"]
    report = session.get(Report, report_id)
    report.scope_id = "project-eng-secret"
    report.classification = "restricted"
    edition = session.get(ReportEdition, edition_id)
    edition.audience_scope_id = "project-eng-secret"
    edition.audience_classification = "restricted"
    session.commit()
    blocked_report = reviewer.post(
        f"/api/v1/reviews/{report_review_id}/decision",
        json={"decision": "approved", "reason": "尝试跨范围审批"},
    )
    assert blocked_report.status_code == 404
    session.expire_all()
    assert session.get(ReportEdition, edition_id).status == "in_review"


def test_schedule_requires_report_and_current_edition_read(reviewer, admin, analyst, session):
    report = Report(
        id="report-schedule-secret",
        title="受限项目报告",
        kind="weekly",
        scope_id="project-eng-secret",
        classification="restricted",
        owner_id="usr_eng",
        status="draft",
        current_edition_id="edition-schedule-secret",
    )
    session.add(report)
    session.flush()
    edition = ReportEdition(
        id="edition-schedule-secret",
        report_id=report.id,
        rev=1,
        title=report.title,
        sections=[{"key": "summary", "title": "摘要", "body": "受限正文"}],
        input_refs=[],
        status="draft",
        author_id="usr_eng",
        audience_scope_id="project-eng-secret",
        audience_classification="restricted",
        version=1,
    )
    schedule = ReportSchedule(
        id="schedule-secret",
        report_id=report.id,
        cadence="weekly",
        timezone="Asia/Shanghai",
        enabled=True,
        scope_id="team-product",
    )
    session.add_all([edition, schedule])
    session.commit()
    editions_before = session.scalar(
        select(func.count(ReportEdition.id)).where(ReportEdition.report_id == report.id)
    )

    for client in (reviewer, admin, analyst):
        create = client.post("/api/v1/schedules", json={"reportId": report.id, "cadence": "weekly"})
        assert create.status_code == 404, create.text
        run = client.post("/api/v1/schedules/schedule-secret/run", json={"localDate": "2026-12-30"})
        assert run.status_code == 404, run.text
        assert "受限正文" not in run.text
    session.expire_all()
    assert session.scalar(select(func.count(ReportEdition.id)).where(ReportEdition.report_id == report.id)) == editions_before


def test_threads_hide_revoked_answers_and_missing_detail_returns_404(analyst, session):
    first = analyst.post("/api/v1/answers", json={"question": "云舟推理 API 价格有什么变化？"})
    assert first.status_code == 201, first.text
    first_data = first.json()["data"]
    thread_id = first_data["threadId"]
    first_answer_id = first_data["id"]
    follow = analyst.post(
        "/api/v1/answers",
        json={"question": "量子香蕉火星殖民计划的市场份额是多少？", "threadId": thread_id},
    )
    assert follow.status_code == 201, follow.text
    follow_data = follow.json()["data"]
    second_answer_id = follow_data["id"]

    listing = analyst.get("/api/v1/threads")
    assert listing.status_code == 200
    thread = next(item for item in listing.json()["data"]["items"] if item["id"] == thread_id)
    assert thread["answerCount"] == 2
    assert {answer["id"] for answer in thread["answers"]} == {first_answer_id, second_answer_id}

    # Revoke only the first answer; the thread remains but only the readable answer is counted.
    session.add(ObjectACL(object_type="answer", object_id=first_answer_id, user_id="usr_analyst", effect="deny"))
    session.commit()
    partial = analyst.get("/api/v1/threads")
    partial_text = partial.text
    assert first_data["question"] not in partial_text
    assert first_data["shortAnswer"] not in partial_text
    assert first_answer_id not in partial_text
    partial_thread = next(item for item in partial.json()["data"]["items"] if item["id"] == thread_id)
    assert partial_thread["answerCount"] == 1
    assert [answer["id"] for answer in partial_thread["answers"]] == [second_answer_id]
    assert partial_thread["title"] == follow_data["question"][:80]
    detail = analyst.get(f"/api/v1/threads/{thread_id}")
    assert detail.status_code == 200
    assert detail.json()["data"]["total"] == 1
    assert first_data["question"] not in detail.text and first_data["shortAnswer"] not in detail.text

    # Revoking the team membership makes every historical answer unreadable: thread excluded / 404.
    membership = session.scalar(
        select(Membership).where(Membership.user_id == "usr_analyst", Membership.scope_id == "team-product")
    )
    session.delete(membership)
    session.commit()
    after_revoke = analyst.get("/api/v1/threads")
    assert after_revoke.status_code == 200
    assert thread_id not in {item["id"] for item in after_revoke.json()["data"]["items"]}
    assert follow_data["question"] not in after_revoke.text
    assert follow_data["shortAnswer"] not in after_revoke.text
    missing = analyst.get(f"/api/v1/threads/{thread_id}")
    assert missing.status_code == 404
    assert follow_data["question"] not in missing.text and follow_data["shortAnswer"] not in missing.text


def test_report_old_edition_is_readable_without_leaking_narrow_current_edition(
    eng, analyst, session
):
    now = utcnow()
    report = Report(
        id="report-audience-rework",
        title="公司范围报告",
        kind="weekly",
        scope_id="company",
        classification="internal",
        owner_id="usr_analyst",
        status="published",
        current_edition_id="edition-audience-current",
        cutoff=now,
    )
    old = ReportEdition(
        id="edition-audience-old",
        report_id=report.id,
        rev=1,
        title="旧版摘要",
        sections=[{"key": "summary", "title": "摘要", "body": "OLD_COMPANY_MARKER"}],
        input_refs=[],
        status="superseded",
        author_id="usr_analyst",
        approver_id="usr_reviewer",
        audience_scope_id="company",
        audience_classification="internal",
        published_at=now - timedelta(days=2),
        merged_into_edition_id="edition-audience-current",
        version=2,
    )
    current = ReportEdition(
        id="edition-audience-current",
        report_id=report.id,
        rev=2,
        title="当前产品团队摘要",
        sections=[{"key": "summary", "title": "摘要", "body": "CURRENT_TEAM_MARKER"}],
        input_refs=[],
        status="published",
        author_id="usr_analyst",
        approver_id="usr_reviewer",
        audience_scope_id="team-product",
        audience_classification="internal",
        published_at=now,
        version=2,
    )
    session.add_all([report, old, current])
    session.commit()

    assert eng.get("/api/v1/reports/report-audience-rework").status_code == 404
    assert eng.get("/api/v1/reports/report-audience-rework", params={"editionId": "edition-audience-current"}).status_code == 404
    old_link = eng.get(
        "/api/v1/reports/report-audience-rework",
        params={"editionId": "edition-audience-old"},
    )
    assert old_link.status_code == 200, old_link.text
    assert "OLD_COMPANY_MARKER" in old_link.text
    assert "CURRENT_TEAM_MARKER" not in old_link.text
    assert "edition-audience-current" not in old_link.text
    data = old_link.json()["data"]
    assert data["currentEdition"] is None
    assert data["currentEditionId"] is None
    assert [edition["id"] for edition in data["editions"]] == ["edition-audience-old"]
    assert data["requestedEdition"]["id"] == "edition-audience-old"
    assert data["requestedEdition"]["mergedIntoEditionId"] is None
    assert "redirectedToEditionId" not in data
    assert "CURRENT_TEAM_MARKER" not in old_link.text

    analyst_view = analyst.get("/api/v1/reports/report-audience-rework")
    assert analyst_view.status_code == 200, analyst_view.text
    analyst_data = analyst_view.json()["data"]
    assert analyst_data["currentEdition"]["id"] == "edition-audience-current"
    assert {edition["id"] for edition in analyst_data["editions"]} == {
        "edition-audience-old",
        "edition-audience-current",
    }


def test_disable_user_commits_full_cleanup_in_one_transaction(admin, make_client, session):
    created = create_user_via_api(
        admin,
        "atomic.worker@test.local",
        password="password123!",
        display_name="原子停用用户",
        memberships=[{"scopeId": "team-product", "role": "employee"}],
    )
    uid = created["id"]
    worker = make_client("atomic.worker@test.local", "password123!")
    assert worker.get("/api/v1/me").status_code == 200
    extra_session = SessionModel(
        user_id=uid,
        token_hash=token_hash("extra-atomic-session-token"),
        csrf_token="csrf",
        expires_at=utcnow() + timedelta(days=1),
    )
    job = Job(kind="answer", status="queued", payload={"userId": uid}, scope_id="team-product", created_by=uid)
    task = Task(
        title="原子清理任务",
        description="停用后转交",
        event_id="evt-1",
        event_revision_id="evr-1",
        scope_id="team-product",
        classification="internal",
        creator_id="usr_lead",
        assignee_id=uid,
        assignee_role="employee",
        status="open",
        evidence_ids=[],
        version=1,
    )
    delivery = Delivery(
        delivery_key=f"atomic-disable-{uid}",
        rule_id="rule-demo-price",
        channel_id="chn-inapp-product",
        recipient_user_id=uid,
        event_id="evt-1",
        event_revision_id="evr-1",
        mode="event",
        kind="alert",
        state="pending",
    )
    session.add_all([extra_session, job, task, delivery])
    session.commit()
    job_id, task_id, delivery_id = job.id, task.id, delivery.id

    response = admin.post(f"/api/v1/users/{uid}/disable", json={})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["status"] == "disabled" and data["policyVersion"] == 2
    assert data["cancelledJobs"] == 1 and data["reassignedTasks"] == 1 and data["cancelledDeliveries"] == 1

    assert worker.get("/api/v1/me").status_code == 401
    session.expire_all()
    assert session.get(SessionModel, extra_session.id).revoked_at is not None
    assert session.get(Job, job_id).status == "cancelled"
    task_row = session.get(Task, task_id)
    assert task_row.assignee_id is None and task_row.version == 2
    assert session.scalar(
        select(TaskHistory).where(TaskHistory.task_id == task_id, TaskHistory.action == "unassigned")
    ) is not None
    assert session.get(Delivery, delivery_id).state == "cancelled"
    assert session.scalar(
        select(AuditLog).where(AuditLog.action == "user.disable", AuditLog.object_id == uid)
    ) is not None
    assert session.scalar(select(InboxItem).where(InboxItem.task_id == task_id, InboxItem.user_id == "usr_lead")) is not None


def test_disable_user_failure_rolls_back_all_state(admin, make_client, session, monkeypatch):
    created = create_user_via_api(
        admin,
        "rollback.worker@test.local",
        password="password123!",
        display_name="回滚测试用户",
        memberships=[{"scopeId": "team-product", "role": "employee"}],
    )
    uid = created["id"]
    worker = make_client("rollback.worker@test.local", "password123!")
    job = Job(kind="answer", status="queued", payload={"userId": uid}, scope_id="team-product", created_by=uid)
    task = Task(
        title="回滚任务",
        description="失败后不得转交",
        event_id="evt-1",
        event_revision_id="evr-1",
        scope_id="team-product",
        classification="internal",
        creator_id="usr_lead",
        assignee_id=uid,
        assignee_role="employee",
        status="open",
        evidence_ids=[],
        version=1,
    )
    delivery = Delivery(
        delivery_key=f"rollback-disable-{uid}",
        rule_id="rule-demo-price",
        channel_id="chn-inapp-product",
        recipient_user_id=uid,
        event_id="evt-1",
        event_revision_id="evr-1",
        mode="event",
        kind="alert",
        state="pending",
    )
    session.add_all([job, task, delivery])
    session.commit()
    job_id, task_id, delivery_id = job.id, task.id, delivery.id
    history_before = session.scalar(
        select(func.count(TaskHistory.id)).where(TaskHistory.task_id == task_id)
    )

    import app.routers.auth as auth_router

    def fail_notify(*args, **kwargs):
        raise RuntimeError("simulated transaction failure")

    monkeypatch.setattr(auth_router, "notify_user", fail_notify)
    response = admin.post(f"/api/v1/users/{uid}/disable", json={})
    assert response.status_code == 500

    session.expire_all()
    user = session.get(User, uid)
    assert user.status == "active" and user.policy_version == 1
    assert session.get(Job, job_id).status == "queued"
    task_row = session.get(Task, task_id)
    assert task_row.assignee_id == uid and task_row.version == 1
    assert session.scalar(select(func.count(TaskHistory.id)).where(TaskHistory.task_id == task_id)) == history_before
    assert session.get(Delivery, delivery_id).state == "pending"
    assert session.scalar(select(AuditLog).where(AuditLog.action == "user.disable", AuditLog.object_id == uid)) is None
    assert worker.get("/api/v1/me").status_code == 200


def test_local_login_disabled_is_enforced_and_providers_agree(anon, monkeypatch):
    from app.config import reset_settings_cache

    monkeypatch.setenv("FSR_AUTH_LOCAL_ENABLED", "0")
    reset_settings_cache()
    providers = anon.get("/api/v1/auth/providers")
    assert providers.status_code == 200
    data = providers.json()["data"]
    assert data["local"] is False
    assert next(p for p in data["providers"] if p["id"] == "local")["enabled"] is False
    login = anon.post(
        "/api/v1/auth/login",
        json={"email": "analyst@frontier.local", "password": "demo1234!"},
    )
    assert login.status_code == 403
    assert login.json()["error"]["code"] == "LOCAL_LOGIN_DISABLED"
