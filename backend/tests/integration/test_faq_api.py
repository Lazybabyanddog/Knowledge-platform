import uuid
from datetime import UTC, datetime

from sqlalchemy import select, text

from app.core.config import settings
from app.core.security import hash_password
from app.domain.enums import UserStatus
from app.domain.faq import FaqCandidateStatus, FaqEntryStatus
from app.infra.db.models import AppUser, AuditLog, Workspace
from app.infra.db.models.faq import FaqCandidate, FaqEntry
from app.infra.db.repositories import UserRepository

CANDIDATES = "/api/v1/faq-candidates"
ENTRIES = "/api/v1/faq"


def _purge(db) -> None:  # noqa: ANN001
    db.execute(
        text(
            "DELETE FROM faq_hit_log WHERE faq_id IN "
            "(SELECT id FROM faq_entry WHERE question LIKE :question)"
        ),
        {"question": "%API 测试问题%"},
    )
    db.execute(
        text(
            "DELETE FROM faq_alias WHERE faq_id IN "
            "(SELECT id FROM faq_entry WHERE question LIKE :question)"
        ),
        {"question": "%API 测试问题%"},
    )
    db.execute(text("DELETE FROM faq_entry WHERE question LIKE :question"), {"question": "%API 测试问题%"})
    db.execute(
        text("DELETE FROM faq_candidate WHERE representative_question LIKE :question"),
        {"question": "%API 测试问题%"},
    )
    db.commit()


def test_faq_management_requires_qa_manage(
    client, auth_headers, role_headers, db  # noqa: ANN001
) -> None:
    _purge(db)
    admin = db.query(AppUser).filter(AppUser.username == settings.seed_admin_username).one()
    now = datetime.now(UTC)
    candidate = FaqCandidate(
        workspace_id=admin.workspace_id,
        sensitivity="public",
        window_start=now,
        representative_question="FAQ API 测试问题？",
        representative_hash="api-test-hash",
        answer="FAQ API 测试答案",
        hit_count=5,
        status=FaqCandidateStatus.DRAFT.value,
        first_seen_at=now,
        last_seen_at=now,
    )
    db.add(candidate)
    db.commit()

    viewer = role_headers(["viewer"])
    assert client.get(CANDIDATES, headers=viewer).status_code == 403
    assert client.get(ENTRIES, headers=viewer).status_code == 403

    listed = client.get(CANDIDATES, headers=auth_headers)
    assert listed.status_code == 200, listed.text
    items = listed.json()["data"]["items"]
    assert any(item["id"] == str(candidate.id) for item in items)

    published = client.post(
        f"{CANDIDATES}/{candidate.id}/publish",
        headers=auth_headers,
        json={"aliases": []},
    )
    assert published.status_code == 200, published.text
    faq_id = published.json()["data"]["id"]
    assert published.json()["data"]["status"] == FaqEntryStatus.PUBLISHED.value

    entries = client.get(ENTRIES, headers=auth_headers)
    assert entries.status_code == 200, entries.text
    assert any(item["id"] == faq_id for item in entries.json()["data"]["items"])

    logs = client.get(f"{ENTRIES}/{faq_id}/hit-logs", headers=auth_headers)
    assert logs.status_code == 200, logs.text
    assert logs.json()["data"]["total"] == 0

    offline = client.post(f"{ENTRIES}/{faq_id}/offline", headers=auth_headers)
    assert offline.status_code == 200, offline.text
    assert offline.json()["data"]["status"] == FaqEntryStatus.OFFLINE.value

    republished = client.post(f"{ENTRIES}/{faq_id}/publish", headers=auth_headers)
    assert republished.status_code == 200, republished.text
    assert republished.json()["data"]["status"] == FaqEntryStatus.PUBLISHED.value

    db.rollback()
    actions = set(
        db.scalars(select(AuditLog.action).where(AuditLog.object_id == faq_id)).all()
    )
    assert {"faq.publish", "faq.offline"} <= actions

    _purge(db)


def test_faq_detail_is_workspace_scoped(
    client, db, cleanup_user  # noqa: ANN001
) -> None:
    admin = db.query(AppUser).filter(AppUser.username == settings.seed_admin_username).one()
    entry = FaqEntry(
        workspace_id=admin.workspace_id,
        sensitivity="public",
        question="FAQ 隔离测试问题？",
        answer="隔离测试答案",
        status=FaqEntryStatus.PUBLISHED.value,
    )
    db.add(entry)
    db.flush()

    workspace = Workspace(name="FAQ 隔离空间", slug=f"faq-scope-{uuid.uuid4().hex[:8]}")
    db.add(workspace)
    db.flush()
    username = f"faq_scope_{uuid.uuid4().hex[:8]}"
    user = AppUser(
        workspace_id=workspace.id,
        username=username,
        password_hash=hash_password("Passw0rd!23"),
        display_name="FAQ 隔离测试用户",
        status=UserStatus.ACTIVE.value,
    )
    db.add(user)
    db.flush()
    UserRepository(db).set_roles(user.id, UserRepository(db).role_ids_by_codes(["admin"]))
    cleanup_user.append(username)
    db.commit()

    login = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": "Passw0rd!23"},
    )
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    detail = client.get(f"{ENTRIES}/{entry.id}", headers=headers)
    assert detail.status_code == 404

    db.delete(entry)
    db.delete(user)
    db.delete(workspace)
    db.commit()
