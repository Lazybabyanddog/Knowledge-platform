import uuid

from sqlalchemy import select, text

from app.core.config import settings
from app.domain.faq import FaqEntryStatus, normalize_question, question_hash
from app.infra.cache.faq_cache import FaqCache
from app.infra.db.models import AppUser
from app.infra.db.models.faq import FaqAlias, FaqEntry, FaqHitLog
from app.infra.db.models.qa import QaRecord
from app.infra.llm import provider


class FakeRedis:
    def __init__(self) -> None:
        self.strings: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}

    def get(self, key: str) -> str | None:
        return self.strings.get(key)

    def setex(self, key: str, ttl: int, value: str) -> None:  # noqa: ARG002
        self.strings[key] = value

    def sadd(self, key: str, member: str) -> None:
        self.sets.setdefault(key, set()).add(member)

    def smembers(self, key: str) -> set[str]:
        return set(self.sets.get(key, set()))

    def delete(self, *keys: str) -> None:
        for key in keys:
            self.strings.pop(key, None)
            self.sets.pop(key, None)


def _purge(db, question: str) -> None:  # noqa: ANN001
    pattern = f"%{question}%"
    db.execute(
        text(
            "DELETE FROM faq_hit_log WHERE faq_id IN "
            "(SELECT id FROM faq_entry WHERE question LIKE :question)"
        ),
        {"question": pattern},
    )
    db.execute(
        text(
            "DELETE FROM faq_alias WHERE faq_id IN "
            "(SELECT id FROM faq_entry WHERE question LIKE :question)"
        ),
        {"question": pattern},
    )
    db.execute(text("DELETE FROM faq_entry WHERE question LIKE :question"), {"question": pattern})
    db.execute(text("DELETE FROM qa_record WHERE question LIKE :question"), {"question": pattern})
    db.commit()


def test_ask_stream_returns_faq_without_qa_record(
    client, auth_headers, db, monkeypatch  # noqa: ANN001
) -> None:
    question = "FAQ SSE 测试问题？精确匹配"
    _purge(db, question)
    monkeypatch.setattr(settings, "faq_enabled", True)
    monkeypatch.setattr(
        "app.api.v1.retrieval.FaqCache",
        lambda: FaqCache(FakeRedis(), version=f"ask-test-{uuid.uuid4().hex[:8]}"),
    )

    def _no_model() -> None:
        raise AssertionError("FAQ 精确命中不应调用模型配置检查")

    monkeypatch.setattr(provider, "is_embedding_configured", _no_model)

    admin = db.query(AppUser).filter(AppUser.username == settings.seed_admin_username).one()
    entry = FaqEntry(
        workspace_id=admin.workspace_id,
        sensitivity="public",
        question=question,
        answer="FAQ 缓存答案",
        sources=[{"index": 1, "title": "FAQ 来源", "snippet": "命中来源快照"}],
        status=FaqEntryStatus.PUBLISHED.value,
    )
    db.add(entry)
    db.flush()
    normalized = normalize_question(question)
    db.add(
        FaqAlias(
            faq_id=entry.id,
            workspace_id=entry.workspace_id,
            sensitivity="public",
            normalized_question=normalized,
            question_hash=question_hash(normalized),
        )
    )
    db.commit()

    response = client.post(
        "/api/v1/retrieval/ask", headers=auth_headers, json={"question": question}
    )
    assert response.status_code == 200, response.text
    body = response.text

    assert "event: sources" in body
    assert "event: delta" in body
    assert '"text": "FAQ 缓存答案"' in body
    assert '"faq_id": "' + str(entry.id) in body
    assert '"match_type": "exact"' in body
    assert '"qa_record_id"' not in body

    db.rollback()
    records = db.scalars(select(QaRecord.id).where(QaRecord.question == question)).all()
    assert records == []
    logs = db.scalars(select(FaqHitLog).where(FaqHitLog.faq_id == entry.id)).all()
    assert len(logs) == 1
    assert logs[0].match_type == "exact"

    _purge(db, question)
