import uuid

from sqlalchemy import text

from app.core.config import settings
from app.infra.db.models import AppUser, Workspace
from app.infra.db.models.faq import FaqAlias, FaqEntry, FaqHitLog
from app.infra.db.repositories.faq_repository import FaqRepository


def _purge_faq_test_data(db) -> None:  # noqa: ANN001
    db.execute(
        text(
            "DELETE FROM faq_hit_log WHERE faq_id IN "
            "(SELECT id FROM faq_entry WHERE question LIKE :question)"
        ),
        {"question": "%重置密码%"},
    )
    db.execute(
        text(
            "DELETE FROM faq_alias WHERE question_hash = :legacy "
            "OR question_hash LIKE :prefix"
        ),
        {"legacy": "same-hash", "prefix": "faq-test-%"},
    )
    db.execute(text("DELETE FROM faq_entry WHERE question LIKE :question"), {"question": "%重置密码%"})
    db.execute(text("DELETE FROM workspace WHERE slug LIKE :prefix"), {"prefix": "faq-test-%"})
    db.commit()


def _make_entry(db, workspace_id, sensitivity: str) -> FaqEntry:  # noqa: ANN001
    entry = FaqEntry(
        workspace_id=workspace_id,
        sensitivity=sensitivity,
        question="如何重置密码？",
        answer="在个人中心点击重置密码。",
        status="published",
    )
    db.add(entry)
    db.flush()
    return entry


def _make_alias(db, entry: FaqEntry, question_hash: str, vec: list[float]) -> FaqAlias:  # noqa: ANN001
    alias = FaqAlias(
        faq_id=entry.id,
        workspace_id=entry.workspace_id,
        sensitivity=entry.sensitivity,
        normalized_question="如何重置密码",
        question_hash=question_hash,
        question_vec=vec,
    )
    db.add(alias)
    db.flush()
    return alias


def test_faq_repository_scopes_alias_and_hit_logs(db) -> None:  # noqa: ANN001
    _purge_faq_test_data(db)

    admin = db.query(AppUser).filter(AppUser.username == settings.seed_admin_username).one()
    hash_value = f"faq-test-{uuid.uuid4().hex[:12]}"
    other = Workspace(name="FAQ 测试空间", slug=f"faq-test-{uuid.uuid4().hex[:8]}")
    db.add(other)
    db.flush()

    public_entry = _make_entry(db, admin.workspace_id, "public")
    secret_entry = _make_entry(db, admin.workspace_id, "secret")
    other_entry = _make_entry(db, other.id, "public")

    vector = [0.0] * 1024
    vector[0] = 1.0
    public_alias = _make_alias(db, public_entry, hash_value, vector)
    secret_alias = _make_alias(db, secret_entry, hash_value, vector)
    other_alias = _make_alias(db, other_entry, hash_value, vector)

    repo = FaqRepository(db)
    repo.add_hit_log(
        FaqHitLog(
            faq_id=public_entry.id,
            workspace_id=admin.workspace_id,
            match_type="exact",
            question="如何重置密码？",
        )
    )
    repo.add_hit_log(
        FaqHitLog(
            faq_id=secret_entry.id,
            workspace_id=admin.workspace_id,
            match_type="semantic",
            question="如何重置密码？",
        )
    )
    db.commit()

    assert repo.find_exact_alias(admin.workspace_id, ["public"], hash_value).id == public_alias.id
    assert repo.find_exact_alias(admin.workspace_id, ["secret"], hash_value).id == secret_alias.id
    assert repo.find_exact_alias(other.id, ["public"], hash_value).id == other_alias.id
    assert repo.find_exact_alias(other.id, ["secret"], hash_value) is None

    nearest = repo.find_nearest_alias(admin.workspace_id, ["public"], vector, 0.01)
    assert nearest is not None
    assert nearest.id == public_alias.id

    public_logs, public_total = repo.list_hit_logs(
        public_entry.id, admin.workspace_id, ["public"]
    )
    assert public_total == 1
    assert public_logs[0].faq_id == public_entry.id

    hidden_logs, hidden_total = repo.list_hit_logs(
        public_entry.id, admin.workspace_id, ["secret"]
    )
    assert hidden_total == 0
    assert hidden_logs == []

    assert repo.get_entry(public_entry.id, other.id, ["public", "secret"]) is None

    _purge_faq_test_data(db)
