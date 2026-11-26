import uuid
from datetime import UTC, datetime

from sqlalchemy import text

from app.core.config import settings
from app.core.deps import Principal
from app.domain.faq import FaqEntryStatus, normalize_question, question_hash
from app.domain.policies import Permission
from app.domain.visibility import highest_sensitivity
from app.infra.cache.faq_cache import FaqCache
from app.infra.db.models import AppUser
from app.infra.db.models.faq import FaqAlias, FaqEntry
from app.services.faq_service import FaqService


class FakeRedis:
    def __init__(self) -> None:
        self.strings: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.fail = False

    def _check(self) -> None:
        if self.fail:
            raise RuntimeError("redis down")

    def get(self, key: str) -> str | None:
        self._check()
        return self.strings.get(key)

    def setex(self, key: str, ttl: int, value: str) -> None:  # noqa: ARG002
        self._check()
        self.strings[key] = value

    def sadd(self, key: str, member: str) -> None:
        self._check()
        self.sets.setdefault(key, set()).add(member)

    def smembers(self, key: str) -> set[str]:
        self._check()
        return set(self.sets.get(key, set()))

    def delete(self, *keys: str) -> None:
        self._check()
        for key in keys:
            self.strings.pop(key, None)
            self.sets.pop(key, None)


def _purge(db) -> None:  # noqa: ANN001
    pattern = "%缓存一致性测试%"
    db.execute(
        text(
            "DELETE FROM faq_alias WHERE faq_id IN "
            "(SELECT id FROM faq_entry WHERE question LIKE :question)"
        ),
        {"question": pattern},
    )
    db.execute(text("DELETE FROM faq_entry WHERE question LIKE :question"), {"question": pattern})
    db.commit()


def test_cache_is_filled_then_invalidated_on_update(db, monkeypatch) -> None:  # noqa: ANN001
    _purge(db)
    monkeypatch.setattr(settings, "faq_enabled", True)
    question = "缓存一致性测试问题？"
    admin = db.query(AppUser).filter(AppUser.username == settings.seed_admin_username).one()
    principal = Principal(
        user=admin,
        roles=["admin"],
        permissions=frozenset(item.value for item in Permission),
    )

    entry = FaqEntry(
        workspace_id=admin.workspace_id,
        sensitivity="public",
        question=question,
        answer="旧答案",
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

    client = FakeRedis()
    cache = FaqCache(client, version=f"consistency-{uuid.uuid4().hex[:8]}")
    service = FaqService(db, cache)
    key = cache.exact_key(
        admin.workspace_id,
        highest_sensitivity(["public", "internal", "confidential", "secret"]),
        question_hash(normalized),
    )

    hit, match, _ = service.resolve_hit(principal, question)
    assert hit is not None
    assert match.value == "exact"
    assert cache.get(key) is not None

    service.update_entry(principal, entry.id, answer="新答案")
    db.commit()
    assert cache.get(key) is None

    hit, _, _ = service.resolve_hit(principal, question)
    assert hit is not None
    assert hit.answer == "新答案"
    assert cache.get(key) is not None

    _purge(db)


def test_cache_failure_degrades_to_database(db, monkeypatch) -> None:  # noqa: ANN001
    _purge(db)
    monkeypatch.setattr(settings, "faq_enabled", True)
    question = "缓存一致性测试降级问题？"
    admin = db.query(AppUser).filter(AppUser.username == settings.seed_admin_username).one()
    principal = Principal(
        user=admin,
        roles=["admin"],
        permissions=frozenset(item.value for item in Permission),
    )
    entry = FaqEntry(
        workspace_id=admin.workspace_id,
        sensitivity="public",
        question=question,
        answer="降级答案",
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

    client = FakeRedis()
    client.fail = True
    service = FaqService(db, FaqCache(client, version="fallback-test"))

    hit, match, _ = service.resolve_hit(principal, question)
    assert hit is not None
    assert hit.answer == "降级答案"
    assert match.value == "exact"

    _purge(db)
