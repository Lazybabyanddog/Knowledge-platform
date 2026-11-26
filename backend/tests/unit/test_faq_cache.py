import uuid

from app.core.config import settings
from app.infra.cache.faq_cache import FaqCache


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


def test_faq_cache_hit_fill_and_invalidate() -> None:
    client = FakeRedis()
    cache = FaqCache(client, version="v1", ttl_seconds=60)
    faq_id = uuid.uuid4()
    workspace_id = uuid.uuid4()
    key = cache.exact_key(workspace_id, "public", "hash-1")
    payload = {"faq_id": str(faq_id), "answer": "答案"}

    assert cache.get(key) is None
    cache.set(key, faq_id, payload)
    assert cache.get(key) == payload
    assert key in client.sets[cache.registry_key(faq_id)]

    cache.invalidate(faq_id)
    assert cache.get(key) is None
    assert cache.registry_key(faq_id) not in client.sets


def test_faq_cache_degrades_when_redis_fails() -> None:
    client = FakeRedis()
    cache = FaqCache(client, version="v1")
    faq_id = uuid.uuid4()
    key = cache.semantic_key(uuid.uuid4(), "internal", "hash-2")

    client.fail = True
    assert cache.get(key) is None
    cache.set(key, faq_id, {"faq_id": str(faq_id)})
    cache.invalidate(faq_id)


def test_faq_cache_versions_are_isolated() -> None:
    client = FakeRedis()
    v1 = FaqCache(client, version="v1")
    v2 = FaqCache(client, version="v2")
    workspace_id = uuid.uuid4()
    faq_id = uuid.uuid4()

    v1.set(v1.exact_key(workspace_id, "public", "hash"), faq_id, {"answer": "old"})
    v2.set(v2.exact_key(workspace_id, "public", "hash"), faq_id, {"answer": "new"})

    assert v1.get(v1.exact_key(workspace_id, "public", "hash"))["answer"] == "old"
    assert v2.get(v2.exact_key(workspace_id, "public", "hash"))["answer"] == "new"


def test_faq_cache_uses_configured_version(monkeypatch) -> None:
    monkeypatch.setattr(settings, "faq_cache_version", "v9")
    cache = FaqCache(FakeRedis())

    assert cache.version == "v9"
