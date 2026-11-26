import uuid
from datetime import UTC, datetime

from sqlalchemy import text

from app.core.config import settings
from app.core.deps import Principal
from app.domain.faq import FaqEntryStatus, FaqMatchType, normalize_question, question_hash
from app.domain.policies import Permission
from app.infra.cache.faq_cache import FaqCache
from app.infra.db.models import AppUser
from app.infra.db.models.faq import FaqAlias, FaqEntry
from app.infra.llm import provider
from app.services.faq_service import FaqService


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


def _purge(db) -> None:  # noqa: ANN001
    db.execute(
        text(
            "DELETE FROM faq_alias WHERE faq_id IN "
            "(SELECT id FROM faq_entry WHERE question LIKE :question)"
        ),
        {"question": "%命中测试%"},
    )
    db.execute(text("DELETE FROM faq_entry WHERE question LIKE :question"), {"question": "%命中测试%"})
    db.commit()


def test_resolve_hit_prefers_exact_and_falls_back_to_semantic(db, monkeypatch) -> None:  # noqa: ANN001
    _purge(db)
    monkeypatch.setattr(settings, "faq_enabled", True)
    monkeypatch.setattr(settings, "faq_match_similarity", 0.95)
    monkeypatch.setattr(provider, "is_embedding_configured", lambda: True)

    admin = db.query(AppUser).filter(AppUser.username == settings.seed_admin_username).one()
    principal = Principal(
        user=admin,
        roles=["admin"],
        permissions=frozenset(item.value for item in Permission),
    )
    entry = FaqEntry(
        workspace_id=admin.workspace_id,
        sensitivity="public",
        question="如何重置密码？命中测试",
        answer="在个人中心重置。",
        status=FaqEntryStatus.PUBLISHED.value,
    )
    db.add(entry)
    db.flush()

    vector = [0.0] * 1024
    vector[0] = 1.0
    normalized = normalize_question("如何 重置密码？")
    db.add(
        FaqAlias(
            faq_id=entry.id,
            workspace_id=entry.workspace_id,
            sensitivity="public",
            normalized_question=normalized,
            question_hash=question_hash(normalized),
            question_vec=vector,
        )
    )
    db.commit()
    monkeypatch.setattr(provider, "embed_texts", lambda texts: [vector] * len(texts))

    cache = FaqCache(FakeRedis(), version="faq-hit-test")
    service = FaqService(db, cache)

    exact_entry, exact_match, no_vector = service.resolve_hit(
        principal, "  如何  重置密码？ "
    )
    assert exact_entry is not None
    assert exact_entry.id == entry.id
    assert exact_match == FaqMatchType.EXACT
    assert no_vector is None

    semantic_entry, semantic_match, reused = service.resolve_hit(principal, "怎样重设密码呀？")
    assert semantic_entry is not None
    assert semantic_entry.id == entry.id
    assert semantic_match == FaqMatchType.SEMANTIC
    assert reused == vector

    monkeypatch.setattr(settings, "faq_enabled", False)
    assert service.resolve_hit(principal, "如何重置密码？") == (None, None, None)

    _purge(db)


def test_resolve_hit_skips_semantic_without_embedding(db, monkeypatch) -> None:  # noqa: ANN001
    _purge(db)
    monkeypatch.setattr(settings, "faq_enabled", True)
    monkeypatch.setattr(provider, "is_embedding_configured", lambda: False)

    admin = db.query(AppUser).filter(AppUser.username == settings.seed_admin_username).one()
    principal = Principal(
        user=admin,
        roles=["admin"],
        permissions=frozenset(item.value for item in Permission),
    )
    cache = FaqCache(FakeRedis(), version="faq-no-embed")
    service = FaqService(db, cache)

    assert service.resolve_hit(principal, "随便一个问题") == (None, None, None)
    _purge(db)
