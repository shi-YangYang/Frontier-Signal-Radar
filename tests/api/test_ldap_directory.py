from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from ldap3 import MOCK_SYNC, SUBTREE, Connection, Server
from sqlalchemy import func, select

from app.config import reset_settings_cache
from app.db import utcnow
from app.models import (
    AuditLog,
    Delivery,
    InboxItem,
    Job,
    Membership,
    Session as SessionModel,
    Task,
    TaskHistory,
    User,
)
from app.services import directory

from .conftest import DEMO_PASSWORD, create_user_via_api

BASE_DN = "dc=example,dc=com"
PEOPLE_DN = "ou=people," + BASE_DN
SERVICE_DN = "cn=svc-fsr,ou=services," + BASE_DN
BIND_SECRET = "ldap-bind-secret-sentinel-9f3a7c"
PRODUCT_GROUP = "cn=fsr-product,ou=groups,dc=example,dc=com"
ENG_GROUP = "cn=fsr-engineering,ou=groups,dc=example,dc=com"
ADMIN_GROUP = "cn=fsr-admins,ou=groups,dc=example,dc=com"

LDAP_ENV = {
    "FSR_DIRECTORY_ENABLED": "1",
    "FSR_LDAP_SERVER_URL": "ldaps://ldap.example.test:636",
    "FSR_LDAP_BIND_DN": SERVICE_DN,
    "FSR_LDAP_BIND_PASSWORD_REF": "env:FSR_TEST_LDAP_BIND_PASSWORD",
    "FSR_TEST_LDAP_BIND_PASSWORD": BIND_SECRET,
    "FSR_LDAP_BASE_DN": BASE_DN,
    "FSR_LDAP_USER_FILTER": "(objectClass=inetOrgPerson)",
    "FSR_LDAP_EMAIL_ATTRIBUTE": "mail",
    "FSR_LDAP_NAME_ATTRIBUTE": "displayName",
    "FSR_LDAP_SUBJECT_ATTRIBUTE": "entryDN",
    "FSR_LDAP_SCOPE_MAPPINGS": "[]",
    "FSR_LDAP_ADMIN_GROUP": "",
    "FSR_LDAP_ALLOWED_DOMAINS": "",
    "FSR_LDAP_AUTO_PROVISION": "1",
    "FSR_LDAP_DISABLE_MISSING": "1",
    "FSR_LDAP_MAX_USERS": "5000",
    "FSR_LDAP_TIMEOUT_SECONDS": "2.0",
}


def _env_value(value) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if value is None:
        return ""
    return str(value)


def configure(monkeypatch, **overrides) -> None:
    env = dict(LDAP_ENV)
    for key, value in overrides.items():
        env["FSR_" + key.upper()] = _env_value(value)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    reset_settings_cache()


def person(
    uid: str,
    *,
    email=None,
    name=None,
    cn=None,
    groups=None,
    uac=None,
    dn: str | None = None,
):
    dn = dn or f"uid={uid},{PEOPLE_DN}"
    attrs = {"objectClass": "inetOrgPerson", "sn": uid}
    if email is not None:
        attrs["mail"] = [email]
    if name is not None:
        attrs["displayName"] = [name]
    if cn is not None:
        attrs["cn"] = [cn]
    if groups:
        attrs["memberOf"] = list(groups)
    if uac is not None:
        attrs["userAccountControl"] = [str(uac)]
    return dn, attrs


def build_connection(people):
    conn = Connection(
        Server("mock-ldap"),
        user=SERVICE_DN,
        password=BIND_SECRET,
        client_strategy=MOCK_SYNC,
        raise_exceptions=False,
    )
    conn.strategy.add_entry(
        SERVICE_DN,
        {
            "userPassword": BIND_SECRET,
            "objectClass": "simpleSecurityObject",
            "sn": "svc",
        },
    )
    for dn, attrs in people:
        conn.strategy.add_entry(dn, attrs)
    assert conn.bind(), conn.result
    return conn


class FakeLDAP:
    def __init__(self, people=None):
        self.people = list(people or [])
        self.connect_calls = 0

    def connect(self, cfg, password):
        assert password == BIND_SECRET
        self.connect_calls += 1
        return build_connection(self.people)


class SpyConnection:
    def __init__(self, inner):
        self.inner = inner
        self.calls = []
        self.result = inner.result
        self.extend = SimpleNamespace(standard=SimpleNamespace(paged_search=self._paged_search))

    def _paged_search(self, **kwargs):
        self.calls.append(kwargs)
        inner_generator = self.inner.extend.standard.paged_search(**kwargs)

        def iterator():
            for item in inner_generator:
                yield item
            self.result = self.inner.result

        return iterator()

    def unbind(self):
        self.result = self.inner.result
        return self.inner.unbind()


def get_user(session, email: str) -> User | None:
    session.expire_all()
    return session.scalar(select(User).where(func.lower(User.email) == email.lower()))


def memberships_of(session, user_id: str):
    session.expire_all()
    rows = session.scalars(select(Membership).where(Membership.user_id == user_id)).all()
    return {(row.scope_id, row.role) for row in rows}


def db_snapshot(session):
    session.expire_all()
    users = session.scalars(select(User).order_by(User.id)).all()
    memberships = session.scalars(select(Membership).order_by(Membership.id)).all()
    sessions = session.scalars(select(SessionModel).order_by(SessionModel.id)).all()
    return {
        "users": [
            (
                u.id,
                u.email,
                u.display_name,
                u.status,
                list(u.roles or []),
                u.issuer,
                u.subject,
                u.policy_version,
            )
            for u in users
        ],
        "memberships": [
            (m.user_id, m.scope_id, m.role, m.is_responsible) for m in memberships
        ],
        "sessions": [(s.id, s.revoked_at) for s in sessions],
        "audit_count": session.scalar(select(func.count()).select_from(AuditLog)),
    }


def sync(client, **body):
    return client.post("/api/v1/directory/sync", json=body)


def latest_sync_audit(session) -> AuditLog:
    session.expire_all()
    rows = session.scalars(
        select(AuditLog).where(AuditLog.action == "directory.sync").order_by(AuditLog.created_at.asc())
    ).all()
    assert rows
    return rows[-1]


def test_disabled_directory_returns_503_before_role_check_and_provider_default(anon, analyst, admin):
    for client in (analyst, admin):
        response = client.post("/api/v1/directory/sync", json={})
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "DIRECTORY_NOT_CONFIGURED"
    assert analyst.post("/api/v1/directory/sync").status_code == 503

    data = anon.get("/api/v1/auth/providers").json()["data"]
    assert data["directory"] == {"enabled": False, "configured": False}
    provider = next(item for item in data["providers"] if item["id"] == "directory")
    assert provider["enabled"] is False
    assert provider["type"] == "directory"
    assert provider["status"] == "disabled"


def test_enabled_directory_requires_admin_validates_body_and_reports_provider(
    monkeypatch, admin, analyst, auditor, employee, anon
):
    configure(monkeypatch)
    called = []
    monkeypatch.setattr(directory, "_connect_ldap", lambda cfg, password: called.append(1))

    for client in (analyst, auditor, employee):
        response = client.post("/api/v1/directory/sync", json={})
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "FORBIDDEN"
    assert called == []

    data = anon.get("/api/v1/auth/providers").json()["data"]
    assert data["directory"] == {"enabled": True, "configured": True}
    provider = next(item for item in data["providers"] if item["id"] == "directory")
    assert provider["enabled"] is True
    assert provider["status"] == "configured"
    assert provider["syncUrl"] == "/api/v1/directory/sync"

    bad_dry_run = sync(admin, dryRun="yes")
    assert bad_dry_run.status_code == 422
    assert bad_dry_run.json()["error"]["code"] == "VALIDATION_ERROR"
    bad_disable = sync(admin, disableMissing=1)
    assert bad_disable.status_code == 422
    assert called == []


def test_sync_creates_binds_reconciles_groups_and_admin_and_audits_safely(
    monkeypatch, admin, session
):
    configure(
        monkeypatch,
        ldap_admin_group=ADMIN_GROUP,
        ldap_allowed_domains="corp.example,frontier.local",
        ldap_scope_mappings=json.dumps(
            [
                {"scopeId": "team-product", "groupDn": PRODUCT_GROUP, "role": "analyst"},
                {"scopeId": "team-engineering", "groupDn": ENG_GROUP, "role": "employee"},
            ]
        ),
    )
    session.add(
        User(
            email="taken@corp.example",
            display_name="Taken Identity",
            password_hash=None,
            status="active",
            issuer="oidc:other",
            subject="other-subject",
            roles=[],
            policy_version=1,
        )
    )
    session.add(Membership(user_id="usr_employee", scope_id="project-eng-secret", role="employee"))
    session.commit()

    fake = FakeLDAP(
        [
            person(
                "alice",
                email="alice@corp.example",
                name="Alice Zhang",
                groups=["CN=FSR-Product, OU=Groups, DC=Example, DC=Com", ENG_GROUP],
            ),
            person(
                "bob",
                email="bob@corp.example",
                name="Bob Li",
                groups=[PRODUCT_GROUP, ADMIN_GROUP],
            ),
            person(
                "carol",
                email="employee@frontier.local",
                name="Carol Bound",
                groups=[PRODUCT_GROUP],
            ),
            person("cnonly", email="cnonly@corp.example", cn="C N Only"),
            person("taken", email="taken@corp.example", name="Conflicting"),
            person("badmail", email="not-an-email", name="Bad Mail"),
            person("external", email="external@other.example", name="External"),
        ]
    )
    monkeypatch.setattr(directory, "_connect_ldap", fake.connect)

    response = sync(admin)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    counts = data["counts"]
    assert data["mode"] == "ldap"
    assert data["issuer"].startswith("ldap:")
    assert data["dryRun"] is False
    assert counts["created"] == 3
    assert counts["bound"] == 1
    assert counts["updated"] == 0
    assert counts["skippedConflict"] == 1
    assert counts["skippedInvalidEmail"] == 1
    assert counts["skippedDomainNotAllowed"] == 1
    assert counts["membershipsAdded"] == 7
    assert counts["membershipsRemoved"] == 0
    assert data["errors"] == []
    assert BIND_SECRET not in response.text
    assert "alice@corp.example" not in response.text
    assert "uid=alice" not in response.text

    session.expire_all()
    alice = get_user(session, "alice@corp.example")
    bob = get_user(session, "bob@corp.example")
    carol = get_user(session, "employee@frontier.local")
    cnonly = get_user(session, "cnonly@corp.example")
    assert alice and bob and carol and cnonly
    assert get_user(session, "external@other.example") is None
    assert get_user(session, "not-an-email") is None
    assert get_user(session, "taken@corp.example").issuer == "oidc:other"

    assert alice.status == "active"
    assert alice.password_hash is None
    assert alice.roles == []
    assert alice.policy_version == 1
    assert alice.issuer == data["issuer"]
    assert alice.subject == "uid=alice,ou=people,dc=example,dc=com"
    assert alice.display_name == "Alice Zhang"
    assert memberships_of(session, alice.id) == {
        ("company", "employee"),
        ("team-product", "analyst"),
        ("team-engineering", "employee"),
    }

    assert bob.roles == ["admin"]
    assert bob.password_hash is None
    assert bob.policy_version == 1
    assert memberships_of(session, bob.id) == {("company", "employee"), ("team-product", "analyst")}
    bob_company = session.scalar(
        select(Membership).where(
            Membership.user_id == bob.id, Membership.scope_id == "company", Membership.role == "employee"
        )
    )
    assert bob_company.is_responsible is True
    alice_company = session.scalar(
        select(Membership).where(
            Membership.user_id == alice.id, Membership.scope_id == "company", Membership.role == "employee"
        )
    )
    assert alice_company.is_responsible is False

    assert cnonly.display_name == "C N Only"
    assert cnonly.roles == []
    assert memberships_of(session, cnonly.id) == {("company", "employee")}

    # Binding a local account: subject is the canonical DN, policy_version bumps,
    # manually granted memberships outside mapped scope/role remain intact.
    assert carol.issuer == data["issuer"]
    assert carol.subject == "uid=carol,ou=people,dc=example,dc=com"
    assert carol.display_name == "Carol Bound"
    assert carol.policy_version == 3
    assert memberships_of(session, carol.id) == {
        ("team-product", "employee"),
        ("team-product", "analyst"),
        ("project-eng-secret", "employee"),
    }

    audit = latest_sync_audit(session)
    assert audit.result == "ok"
    assert audit.diff["counts"]["created"] == 3
    audit_text = str(audit.diff)
    for forbidden in (
        BIND_SECRET,
        "alice@corp.example",
        "uid=alice",
        "cn=svc-fsr",
        "ldap-bind-secret",
    ):
        assert forbidden not in audit_text

    # Second pass: Alice leaves the product group; Bob leaves both admin and product groups.
    fake.people = [
        person("alice", email="alice@corp.example", name="Alice Zhang", groups=[ENG_GROUP]),
        person("bob", email="bob@corp.example", name="Bob Li", groups=[]),
        person("carol", email="employee@frontier.local", name="Carol Bound", groups=[PRODUCT_GROUP]),
        person("cnonly", email="cnonly@corp.example", cn="C N Only"),
    ]
    second = sync(admin)
    assert second.status_code == 200, second.text
    counts = second.json()["data"]["counts"]
    assert counts["created"] == 0
    assert counts["bound"] == 0
    assert counts["updated"] == 2
    assert counts["membershipsRemoved"] == 2
    assert counts["rolesRemoved"] == 1
    assert counts["membershipsAdded"] == 0

    session.expire_all()
    alice = get_user(session, "alice@corp.example")
    bob = get_user(session, "bob@corp.example")
    carol = get_user(session, "employee@frontier.local")
    assert memberships_of(session, alice.id) == {
        ("company", "employee"),
        ("team-engineering", "employee"),
    }
    assert memberships_of(session, bob.id) == {("company", "employee")}
    assert bob.roles == []
    assert bob.policy_version == 2
    assert alice.policy_version == 2
    assert carol.policy_version == 3
    assert memberships_of(session, carol.id) == {
        ("team-product", "employee"),
        ("team-product", "analyst"),
        ("project-eng-secret", "employee"),
    }
    # Non-LDAP local admin is never touched by directory role reconciliation.
    assert session.get(User, "usr_admin").roles == ["admin"]

    # Third pass: re-joining the product and admin groups grants the role and membership.
    fake.people = [
        person("alice", email="alice@corp.example", name="Alice Zhang", groups=[ENG_GROUP]),
        person("bob", email="bob@corp.example", name="Bob Li", groups=[PRODUCT_GROUP, ADMIN_GROUP]),
        person("carol", email="employee@frontier.local", name="Carol Bound", groups=[PRODUCT_GROUP]),
        person("cnonly", email="cnonly@corp.example", cn="C N Only"),
    ]
    third = sync(admin)
    assert third.status_code == 200, third.text
    counts = third.json()["data"]["counts"]
    assert counts["updated"] == 1
    assert counts["rolesGranted"] == 1
    assert counts["membershipsAdded"] == 1
    session.expire_all()
    bob = get_user(session, "bob@corp.example")
    assert bob.roles == ["admin"]
    assert bob.policy_version == 3
    assert memberships_of(session, bob.id) == {("company", "employee"), ("team-product", "analyst")}


def test_dry_run_writes_nothing_then_real_sync_applies(monkeypatch, admin, session):
    configure(
        monkeypatch,
        ldap_allowed_domains="corp.example,frontier.local",
        ldap_scope_mappings=json.dumps(
            [{"scopeId": "team-product", "groupDn": PRODUCT_GROUP, "role": "analyst"}]
        ),
    )
    fake = FakeLDAP(
        [
            person("alice", email="alice@corp.example", name="Alice", groups=[PRODUCT_GROUP]),
            person("carol", email="employee@frontier.local", name="Carol", groups=[PRODUCT_GROUP]),
        ]
    )
    monkeypatch.setattr(directory, "_connect_ldap", fake.connect)
    before = db_snapshot(session)

    dry = sync(admin, dryRun=True)
    assert dry.status_code == 200, dry.text
    data = dry.json()["data"]
    assert data["dryRun"] is True
    assert data["applied"] is False
    assert data["counts"]["created"] == 1
    assert data["counts"]["bound"] == 1
    assert data["counts"]["membershipsAdded"] == 3
    assert db_snapshot(session) == before

    real = sync(admin)
    assert real.status_code == 200, real.text
    assert real.json()["data"]["dryRun"] is False
    assert real.json()["data"]["applied"] is True
    assert get_user(session, "alice@corp.example") is not None
    assert get_user(session, "employee@frontier.local").issuer.startswith("ldap:")
    after_real = db_snapshot(session)
    assert after_real != before
    assert latest_sync_audit(session).result == "ok"

    # Dry-run of a missing-user offboarding reports counts but keeps state intact.
    fake.people = [
        person("carol", email="employee@frontier.local", name="Carol", groups=[PRODUCT_GROUP])
    ]
    before_missing = db_snapshot(session)
    dry_disable = sync(admin, dryRun=True)
    assert dry_disable.status_code == 200, dry_disable.text
    assert dry_disable.json()["data"]["counts"]["disabled"] == 1
    assert get_user(session, "alice@corp.example").status == "active"
    assert db_snapshot(session) == before_missing

    real_disable = sync(admin)
    assert real_disable.status_code == 200, real_disable.text
    assert real_disable.json()["data"]["counts"]["disabled"] == 1
    assert get_user(session, "alice@corp.example").status == "disabled"


def test_disable_missing_offboards_sessions_jobs_tasks_and_deliveries(
    monkeypatch, admin, make_client, session
):
    configure(
        monkeypatch,
        ldap_allowed_domains="corp.example,frontier.local",
    )
    fake = FakeLDAP(
        [person("carol", email="employee@frontier.local", name="Carol Local")]
    )
    monkeypatch.setattr(directory, "_connect_ldap", fake.connect)
    assert sync(admin).status_code == 200
    carol_client = make_client("employee@frontier.local", DEMO_PASSWORD)
    assert carol_client.get("/api/v1/me").status_code == 200
    carol = get_user(session, "employee@frontier.local")
    assert carol is not None
    carol_id = carol.id
    version_before = carol.policy_version

    related_job = Job(
        kind="answer",
        status="queued",
        payload={"userId": carol_id},
        scope_id="team-product",
        created_by=carol_id,
    )
    unrelated_job = Job(
        kind="answer",
        status="queued",
        payload={"other": True},
        scope_id="team-product",
        created_by="usr_lead",
    )
    task = Task(
        title="目录离职转交",
        description="停用后转交待分配",
        event_id="evt-1",
        event_revision_id="evr-1",
        scope_id="team-product",
        classification="internal",
        creator_id="usr_lead",
        assignee_id=carol_id,
        assignee_role="employee",
        status="open",
        evidence_ids=[],
        version=1,
    )
    delivery = Delivery(
        delivery_key="ldap-offboard-delivery",
        rule_id="rule-demo-price",
        channel_id="chn-inapp-product",
        recipient_user_id=carol_id,
        event_id="evt-1",
        event_revision_id="evr-1",
        mode="event",
        kind="alert",
        state="pending",
    )
    extra_session = SessionModel(
        user_id=carol_id,
        token_hash="ldap-offboard-extra-session",
        csrf_token="csrf",
        expires_at=utcnow() + timedelta(days=1),
    )
    session.add_all([related_job, unrelated_job, task, delivery, extra_session])
    session.commit()
    job_id, other_job_id, task_id, delivery_id, extra_session_id = (
        related_job.id,
        unrelated_job.id,
        task.id,
        delivery.id,
        extra_session.id,
    )

    fake.people = [person("dave", email="dave@corp.example", name="Dave New")]
    response = sync(admin)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    counts = data["counts"]
    assert counts["disabled"] == 1
    assert counts["created"] == 1
    assert counts["sessionsRevoked"] >= 1
    assert counts["jobsCancelled"] == 1
    assert counts["tasksReassigned"] == 1
    assert counts["deliveriesCancelled"] == 1

    session.expire_all()
    carol = session.get(User, carol_id)
    assert carol.status == "disabled"
    assert carol.policy_version == version_before + 1
    assert carol.issuer.startswith("ldap:")
    assert session.get(Job, job_id).status == "cancelled"
    assert session.get(Job, other_job_id).status == "queued"
    task_row = session.get(Task, task_id)
    assert task_row.assignee_id is None
    assert task_row.version == 2
    assert session.get(Delivery, delivery_id).state == "cancelled"
    assert session.get(SessionModel, extra_session_id).revoked_at is not None
    assert session.scalar(
        select(TaskHistory).where(TaskHistory.task_id == task_id, TaskHistory.action == "unassigned")
    ) is not None
    assert session.scalar(
        select(InboxItem).where(InboxItem.task_id == task_id, InboxItem.user_id == "usr_lead")
    ) is not None
    assert carol_client.get("/api/v1/me").status_code == 401
    disable_audit = session.scalar(
        select(AuditLog).where(AuditLog.action == "user.disable", AuditLog.object_id == carol_id)
    )
    assert disable_audit is not None and disable_audit.diff.get("reason") == "directory_missing"
    directory_audit = latest_sync_audit(session)
    assert directory_audit.result == "ok"
    assert directory_audit.diff["counts"]["disabled"] == 1
    assert "employee@frontier.local" not in str(directory_audit.diff)

    # Request-level disableMissing=false keeps missing users active.
    fake.people = [person("erin", email="erin@corp.example", name="Erin New")]
    skipped = sync(admin, disableMissing=False)
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["data"]["counts"]["disabled"] == 0
    assert skipped.json()["data"]["counts"]["skippedMissing"] == 1
    assert get_user(session, "dave@corp.example").status == "active"

    # Settings-level default false is honored, and request-level true overrides it.
    configure(
        monkeypatch,
        ldap_allowed_domains="corp.example,frontier.local",
        ldap_disable_missing=False,
    )
    monkeypatch.setattr(directory, "_connect_ldap", fake.connect)
    fake.people = [person("erin", email="erin@corp.example", name="Erin New")]
    default_off = sync(admin)
    assert default_off.status_code == 200, default_off.text
    assert default_off.json()["data"]["disableMissing"] is False
    assert default_off.json()["data"]["counts"]["disabled"] == 0
    assert default_off.json()["data"]["counts"]["skippedMissing"] == 1
    assert get_user(session, "dave@corp.example").status == "active"
    override_on = sync(admin, disableMissing=True)
    assert override_on.status_code == 200, override_on.text
    assert override_on.json()["data"]["counts"]["disabled"] == 1
    assert get_user(session, "dave@corp.example").status == "disabled"


def test_empty_directory_or_zero_valid_users_never_disables_everyone(
    monkeypatch, admin, session
):
    configure(monkeypatch, ldap_allowed_domains="corp.example")
    fake = FakeLDAP(
        [
            person("alice", email="alice@corp.example", name="Alice"),
            person("bob", email="bob@corp.example", name="Bob"),
        ]
    )
    monkeypatch.setattr(directory, "_connect_ldap", fake.connect)
    assert sync(admin).status_code == 200

    fake.people = []
    empty = sync(admin)
    assert empty.status_code == 200, empty.text
    data = empty.json()["data"]
    assert data["emptyDirectory"] is True
    assert data["counts"]["disabled"] == 0
    assert data["counts"]["skippedEmptyDirectory"] == 2
    assert get_user(session, "alice@corp.example").status == "active"
    assert get_user(session, "bob@corp.example").status == "active"
    audit = latest_sync_audit(session)
    assert audit.result == "ok"
    assert audit.diff["emptyDirectory"] is True
    assert audit.diff["counts"]["skippedEmptyDirectory"] == 2

    # Entries exist but none has a valid email: still zero valid users, still protected.
    fake.people = [person("bad", email="broken", name="Broken")]
    invalid = sync(admin)
    assert invalid.status_code == 200, invalid.text
    data = invalid.json()["data"]
    assert data["emptyDirectory"] is True
    assert data["counts"]["skippedInvalidEmail"] == 1
    assert data["counts"]["skippedEmptyDirectory"] == 2
    assert data["counts"]["disabled"] == 0
    assert get_user(session, "alice@corp.example").status == "active"
    assert get_user(session, "bob@corp.example").status == "active"


def test_auto_provision_false_binds_existing_but_skips_new(monkeypatch, admin, session):
    configure(
        monkeypatch,
        ldap_auto_provision=False,
        ldap_allowed_domains="corp.example,frontier.local",
    )
    fake = FakeLDAP(
        [
            person("carol", email="employee@frontier.local", name="Carol Local"),
            person("newbie", email="newbie@corp.example", name="New Bee"),
        ]
    )
    monkeypatch.setattr(directory, "_connect_ldap", fake.connect)
    response = sync(admin)
    assert response.status_code == 200, response.text
    counts = response.json()["data"]["counts"]
    assert counts["created"] == 0
    assert counts["bound"] == 1
    assert counts["skippedProvisioningDisabled"] == 1
    assert get_user(session, "newbie@corp.example") is None
    carol = get_user(session, "employee@frontier.local")
    assert carol.issuer.startswith("ldap:")
    assert carol.subject == "uid=carol,ou=people,dc=example,dc=com"
    assert carol.policy_version == 2


def test_sync_without_request_body_uses_defaults(monkeypatch, admin, session):
    configure(monkeypatch, ldap_allowed_domains="corp.example")
    fake = FakeLDAP([person("alice", email="alice@corp.example", name="Alice")])
    monkeypatch.setattr(directory, "_connect_ldap", fake.connect)
    response = admin.post("/api/v1/directory/sync")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["dryRun"] is False
    assert data["counts"]["created"] == 1
    assert get_user(session, "alice@corp.example") is not None


def test_disabled_users_are_not_reenabled_and_uac_disable_bit_is_honored(
    monkeypatch, admin, session
):
    configure(monkeypatch, ldap_allowed_domains="corp.example")
    fake = FakeLDAP(
        [
            person("alice", email="alice@corp.example", name="Alice"),
            person("bob", email="bob@corp.example", name="Bob"),
        ]
    )
    monkeypatch.setattr(directory, "_connect_ldap", fake.connect)
    assert sync(admin).status_code == 200
    alice = get_user(session, "alice@corp.example")
    bob = get_user(session, "bob@corp.example")
    alice_id, bob_id = alice.id, bob.id
    disabled = admin.post(f"/api/v1/users/{alice_id}/disable", json={})
    assert disabled.status_code == 200, disabled.text
    alice = get_user(session, "alice@corp.example")
    assert alice.status == "disabled"
    alice_version = alice.policy_version
    alice_name = alice.display_name

    fake.people = [
        person("alice", email="alice@corp.example", name="Alice Renamed", uac=512),
        person("bob", email="bob@corp.example", name="Bob", uac=514),
        person("charlie", email="charlie@corp.example", name="Charlie", uac=514),
    ]
    response = sync(admin)
    assert response.status_code == 200, response.text
    counts = response.json()["data"]["counts"]
    assert counts["disabled"] == 1
    assert counts["skippedDisabled"] == 1
    assert counts["skippedDirectoryDisabled"] == 1
    assert counts["created"] == 0
    alice = get_user(session, "alice@corp.example")
    bob = get_user(session, "bob@corp.example")
    assert alice.status == "disabled"
    assert alice.policy_version == alice_version
    assert alice.display_name == alice_name
    assert bob.status == "disabled"
    assert bob.policy_version == 2
    assert get_user(session, "charlie@corp.example") is None

    # Even if the directory re-enables Alice/Bob, sync never re-enables local disabled state.
    fake.people = [
        person("alice", email="alice@corp.example", name="Alice", uac=512),
        person("bob", email="bob@corp.example", name="Bob", uac=512),
        person("charlie", email="charlie@corp.example", name="Charlie", uac=512),
    ]
    again = sync(admin)
    assert again.status_code == 200, again.text
    counts = again.json()["data"]["counts"]
    assert counts["skippedDisabled"] == 2
    assert counts["created"] == 1
    assert counts["disabled"] == 0
    assert get_user(session, "alice@corp.example").status == "disabled"
    assert get_user(session, "bob@corp.example").status == "disabled"
    assert get_user(session, "charlie@corp.example").status == "active"


def test_last_admin_is_protected_on_admin_demotion_and_disable(monkeypatch, admin, session):
    configure(
        monkeypatch,
        ldap_admin_group=ADMIN_GROUP,
        ldap_allowed_domains="corp.example,frontier.local",
    )
    fake = FakeLDAP(
        [
            person(
                "root",
                email="admin@frontier.local",
                name="Root Admin",
                groups=[ADMIN_GROUP],
            )
        ]
    )
    monkeypatch.setattr(directory, "_connect_ldap", fake.connect)
    first = sync(admin)
    assert first.status_code == 200, first.text
    assert first.json()["data"]["counts"]["bound"] == 1
    root = get_user(session, "admin@frontier.local")
    assert root.roles == ["admin"]
    assert root.issuer.startswith("ldap:")

    # Removing the admin group must not demote the only active admin.
    fake.people = [person("root", email="admin@frontier.local", name="Root Admin", groups=[])]
    demote = sync(admin)
    assert demote.status_code == 200, demote.text
    assert demote.json()["data"]["counts"]["skippedLastAdmin"] == 1
    assert demote.json()["data"]["counts"]["rolesRemoved"] == 0
    assert get_user(session, "admin@frontier.local").roles == ["admin"]

    # Missing from directory: the only active admin is not disabled.
    fake.people = [person("dave", email="dave@corp.example", name="Dave")]
    missing = sync(admin)
    assert missing.status_code == 200, missing.text
    counts = missing.json()["data"]["counts"]
    assert counts["skippedLastAdmin"] == 1
    assert counts["disabled"] == 0
    root = get_user(session, "admin@frontier.local")
    assert root.status == "active"
    assert root.roles == ["admin"]


def test_exceeding_max_users_fails_without_partial_writes(monkeypatch, admin, session):
    configure(monkeypatch, ldap_max_users=2, ldap_allowed_domains="corp.example")
    fake = FakeLDAP(
        [
            person("alice", email="alice@corp.example", name="Alice"),
            person("bob", email="bob@corp.example", name="Bob"),
            person("carol", email="carol@corp.example", name="Carol"),
        ]
    )
    monkeypatch.setattr(directory, "_connect_ldap", fake.connect)
    before_users = session.scalar(select(func.count()).select_from(User))
    before_memberships = session.scalar(select(func.count()).select_from(Membership))

    response = sync(admin)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "DIRECTORY_TOO_MANY_USERS"
    assert BIND_SECRET not in response.text
    session.expire_all()
    assert session.scalar(select(func.count()).select_from(User)) == before_users
    assert session.scalar(select(func.count()).select_from(Membership)) == before_memberships
    for email in ("alice@corp.example", "bob@corp.example", "carol@corp.example"):
        assert get_user(session, email) is None
    audit = latest_sync_audit(session)
    assert audit.result == "failed"
    assert audit.diff["errors"] == [{"code": "DIRECTORY_TOO_MANY_USERS"}]
    assert audit.diff["counts"]["created"] == 0
    assert BIND_SECRET not in str(audit.diff)
    assert "alice@corp.example" not in str(audit.diff)


@pytest.mark.parametrize(
    "overrides,expected_status,expected_code,forbidden",
    [
        ({"ldap_base_dn": ""}, 503, "DIRECTORY_NOT_CONFIGURED", None),
        ({"ldap_server_url": "http://ldap.example.test"}, 422, "DIRECTORY_CONFIG_INVALID", None),
        ({"ldap_server_url": "ldap://user:pw@ldap.example.test"}, 422, "DIRECTORY_CONFIG_INVALID", None),
        ({"ldap_user_filter": ""}, 422, "DIRECTORY_CONFIG_INVALID", None),
        ({"ldap_admin_group": "not a dn"}, 422, "DIRECTORY_CONFIG_INVALID", None),
        ({"ldap_scope_mappings": "not-json"}, 422, "DIRECTORY_CONFIG_INVALID", None),
        (
            {
                "ldap_scope_mappings": json.dumps(
                    [{"scopeId": "team-product", "groupDn": PRODUCT_GROUP, "role": "admin"}]
                )
            },
            422,
            "DIRECTORY_CONFIG_INVALID",
            None,
        ),
        (
            {
                "ldap_scope_mappings": json.dumps(
                    [{"scopeId": "missing-scope", "groupDn": PRODUCT_GROUP, "role": "employee"}]
                )
            },
            422,
            "DIRECTORY_CONFIG_INVALID",
            None,
        ),
        (
            {"ldap_bind_password_ref": "plaintext-sentinel-secret"},
            422,
            "DIRECTORY_CREDENTIAL_REF_INVALID",
            "plaintext-sentinel-secret",
        ),
        (
            {"ldap_bind_password_ref": "env:FSR_ABSENT_LDAP_SECRET_XYZ"},
            503,
            "DIRECTORY_CREDENTIAL_UNAVAILABLE",
            "FSR_ABSENT_LDAP_SECRET_XYZ",
        ),
        (
            {"ldap_bind_password_ref": "file:/nonexistent/ldap-secret-sentinel"},
            503,
            "DIRECTORY_CREDENTIAL_UNAVAILABLE",
            "ldap-secret-sentinel",
        ),
    ],
)
def test_invalid_configuration_and_credential_failures_are_audited_safely(
    monkeypatch, admin, session, overrides, expected_status, expected_code, forbidden
):
    configure(monkeypatch, **overrides)
    called = []
    monkeypatch.setattr(directory, "_connect_ldap", lambda cfg, password: called.append(1))
    before_users = session.scalar(select(func.count()).select_from(User))

    response = sync(admin)
    assert response.status_code == expected_status, response.text
    assert response.json()["error"]["code"] == expected_code
    assert called == []
    assert session.scalar(select(func.count()).select_from(User)) == before_users
    for secret in (BIND_SECRET, SERVICE_DN, "alice@corp.example", forbidden or ""):
        if secret:
            assert secret not in response.text

    audit = latest_sync_audit(session)
    assert audit.result == "failed"
    assert audit.diff["errors"] == [{"code": expected_code}]
    assert audit.diff["counts"]["created"] == 0
    audit_text = str(audit.diff)
    for secret in (BIND_SECRET, SERVICE_DN, "alice@corp.example", forbidden or ""):
        if secret:
            assert secret not in audit_text


class SearchFailureConnection:
    def __init__(self):
        self.result = {"result": 1, "description": "operationsError"}
        self.extend = SimpleNamespace(
            standard=SimpleNamespace(
                paged_search=lambda **kwargs: iter([]),
            )
        )

    def unbind(self):
        return None


def test_connection_bind_and_search_failures_are_explicit_and_audited(
    monkeypatch, admin, session
):
    configure(monkeypatch)

    def unavailable(cfg, password):
        raise directory.DirectoryError(
            "DIRECTORY_UNAVAILABLE", "无法连接目录服务。", 502, retryable=True
        )

    monkeypatch.setattr(directory, "_connect_ldap", unavailable)
    conn_failure = sync(admin)
    assert conn_failure.status_code == 502
    assert conn_failure.json()["error"]["code"] == "DIRECTORY_UNAVAILABLE"
    assert BIND_SECRET not in conn_failure.text
    audit = latest_sync_audit(session)
    assert audit.result == "failed"
    assert audit.diff["errors"] == [{"code": "DIRECTORY_UNAVAILABLE"}]
    assert BIND_SECRET not in str(audit.diff) and SERVICE_DN not in str(audit.diff)

    # Failure in dryRun mode must not persist an audit row either.
    audits_before = session.scalar(select(func.count()).select_from(AuditLog))
    dry_failure = sync(admin, dryRun=True)
    assert dry_failure.status_code == 502
    session.expire_all()
    assert session.scalar(select(func.count()).select_from(AuditLog)) == audits_before

    def bind_failed(cfg, password):
        raise directory.DirectoryError(
            "DIRECTORY_BIND_FAILED", "目录服务绑定失败，请检查绑定凭据。", 503
        )

    monkeypatch.setattr(directory, "_connect_ldap", bind_failed)
    bind_failure = sync(admin)
    assert bind_failure.status_code == 503
    assert bind_failure.json()["error"]["code"] == "DIRECTORY_BIND_FAILED"
    assert BIND_SECRET not in bind_failure.text
    assert latest_sync_audit(session).diff["errors"] == [{"code": "DIRECTORY_BIND_FAILED"}]

    monkeypatch.setattr(directory, "_connect_ldap", lambda cfg, password: SearchFailureConnection())
    search_failure = sync(admin)
    assert search_failure.status_code == 502
    assert search_failure.json()["error"]["code"] == "DIRECTORY_SEARCH_FAILED"
    assert latest_sync_audit(session).diff["errors"] == [{"code": "DIRECTORY_SEARCH_FAILED"}]


def test_paged_search_arguments_and_case_insensitive_group_mapping(monkeypatch, admin, session):
    custom_filter = "(&(objectClass=inetOrgPerson)(mail=*@corp.example))"
    mixed_product_group = "CN=FSR-Product, OU=Groups, DC=Example, DC=Com"
    configure(
        monkeypatch,
        ldap_user_filter=custom_filter,
        ldap_allowed_domains="corp.example",
        ldap_scope_mappings=json.dumps(
            [{"scopeId": "team-product", "groupDn": mixed_product_group, "role": "analyst"}]
        ),
    )
    inner = build_connection(
        [
            person(
                "alice",
                email="alice@corp.example",
                name="Alice",
                groups=["cn=fsr-product,ou=groups,dc=example,dc=com"],
            )
        ]
    )
    spy = SpyConnection(inner)
    monkeypatch.setattr(directory, "_connect_ldap", lambda cfg, password: spy)
    response = sync(admin)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["counts"]["created"] == 1
    alice = get_user(session, "alice@corp.example")
    assert alice is not None
    assert memberships_of(session, alice.id) == {
        ("company", "employee"),
        ("team-product", "analyst"),
    }

    assert len(spy.calls) == 1
    call = spy.calls[0]
    assert call["search_base"] == BASE_DN
    assert call["search_filter"] == custom_filter
    assert call["search_scope"] == SUBTREE
    assert call["paged_size"] == directory.PAGE_SIZE
    assert call["generator"] is True
    assert {"mail", "displayName", "cn", "memberOf", "userAccountControl"} <= set(
        call["attributes"]
    )


def test_cn_fallback_and_display_name_update(monkeypatch, admin, session):
    configure(monkeypatch, ldap_allowed_domains="corp.example")
    fake = FakeLDAP([person("alice", email="alice@corp.example", cn="Alice CN")])
    monkeypatch.setattr(directory, "_connect_ldap", fake.connect)
    assert sync(admin).status_code == 200
    alice = get_user(session, "alice@corp.example")
    assert alice.display_name == "Alice CN"

    fake.people = [
        person("alice", email="alice@corp.example", name="Alice Directory Name", cn="Alice CN")
    ]
    renamed = sync(admin)
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["data"]["counts"]["updated"] == 1
    alice = get_user(session, "alice@corp.example")
    assert alice.display_name == "Alice Directory Name"
    # Display-name-only changes do not bump policy_version.
    assert alice.policy_version == 1


def test_unexpected_failure_rolls_back_all_changes_and_audits_failure(
    monkeypatch, admin, session
):
    configure(monkeypatch, ldap_allowed_domains="corp.example")
    fake = FakeLDAP(
        [
            person("alice", email="alice@corp.example", name="Alice"),
            person("bob", email="bob@corp.example", name="Bob"),
        ]
    )
    monkeypatch.setattr(directory, "_connect_ldap", fake.connect)
    original_create = directory._Sync.create_user
    calls = {"count": 0}

    def failing_create(self, entry):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("simulated mid-sync failure")
        return original_create(self, entry)

    monkeypatch.setattr(directory._Sync, "create_user", failing_create)
    before_users = session.scalar(select(func.count()).select_from(User))
    before_memberships = session.scalar(select(func.count()).select_from(Membership))

    response = sync(admin)
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "DIRECTORY_SYNC_FAILED"
    assert BIND_SECRET not in response.text
    session.expire_all()
    assert session.scalar(select(func.count()).select_from(User)) == before_users
    assert session.scalar(select(func.count()).select_from(Membership)) == before_memberships
    assert get_user(session, "alice@corp.example") is None
    assert get_user(session, "bob@corp.example") is None
    audit = latest_sync_audit(session)
    assert audit.result == "failed"
    assert audit.diff["errors"] == [{"code": "DIRECTORY_SYNC_FAILED"}]
    audit_text = str(audit.diff)
    assert BIND_SECRET not in audit_text
    assert "alice@corp.example" not in audit_text and "bob@corp.example" not in audit_text


def test_admin_group_is_authoritative_for_bound_ldap_admin_but_not_local_admin(
    monkeypatch, admin, session
):
    configure(
        monkeypatch,
        ldap_admin_group=ADMIN_GROUP,
        ldap_allowed_domains="corp.example,frontier.local",
    )
    create_user_via_api(
        admin, "bound.admin@frontier.local", password="password123!", roles=["admin"]
    )
    create_user_via_api(
        admin, "local.admin@corp.example", password="password123!", roles=["admin"]
    )
    fake = FakeLDAP(
        [
            person(
                "boundadmin",
                email="bound.admin@frontier.local",
                name="Bound Admin",
                groups=[],
            )
        ]
    )
    monkeypatch.setattr(directory, "_connect_ldap", fake.connect)

    removed = sync(admin)
    assert removed.status_code == 200, removed.text
    counts = removed.json()["data"]["counts"]
    assert counts["bound"] == 1
    assert counts["rolesRemoved"] == 1
    assert get_user(session, "bound.admin@frontier.local").roles == []
    # Non-LDAP local admins are outside directory authority.
    assert get_user(session, "local.admin@corp.example").roles == ["admin"]
    assert get_user(session, "admin@frontier.local").roles == ["admin"]

    fake.people = [
        person(
            "boundadmin",
            email="bound.admin@frontier.local",
            name="Bound Admin",
            groups=[ADMIN_GROUP],
        )
    ]
    granted = sync(admin)
    assert granted.status_code == 200, granted.text
    counts = granted.json()["data"]["counts"]
    assert counts["rolesGranted"] == 1
    assert get_user(session, "bound.admin@frontier.local").roles == ["admin"]
