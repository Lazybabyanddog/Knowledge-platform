"""FAQ 结果缓存：PostgreSQL 是权威，Redis 只做可丢失的加速层。

缓存异常一律降级：读返回未命中，写与失效只记告警，不把异常抛给问答链路。
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from app.core.config import settings
from app.infra.cache.redis_client import get_redis

logger = logging.getLogger(__name__)


class FaqCache:
    def __init__(
        self,
        client: Any | None = None,
        *,
        version: str | None = None,
        ttl_seconds: int | None = None,
    ) -> None:
        self._client = client
        self.version = version or settings.faq_cache_version
        self.ttl_seconds = (
            ttl_seconds if ttl_seconds is not None else settings.faq_cache_ttl_seconds
        )

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = get_redis()
        return self._client

    def exact_key(
        self, workspace_id: uuid.UUID, sensitivity: str, question_hash: str
    ) -> str:
        return f"faq:{self.version}:exact:{workspace_id}:{sensitivity}:{question_hash}"

    def semantic_key(
        self, workspace_id: uuid.UUID, sensitivity: str, question_hash: str
    ) -> str:
        return f"faq:{self.version}:semantic:{workspace_id}:{sensitivity}:{question_hash}"

    def registry_key(self, faq_id: uuid.UUID) -> str:
        return f"faq:{self.version}:keys:{faq_id}"

    def get(self, key: str) -> dict[str, Any] | None:
        try:
            raw = self.client.get(key)
        except Exception:  # noqa: BLE001 - 缓存故障不能影响问答
            logger.warning("FAQ cache read failed: %s", key, exc_info=True)
            return None
        if not raw:
            return None
        try:
            payload = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            logger.warning("FAQ cache payload is invalid: %s", key)
            self.delete(key)
            return None
        return payload if isinstance(payload, dict) else None

    def set(self, key: str, faq_id: uuid.UUID, payload: dict[str, Any]) -> None:
        try:
            self.client.setex(
                key,
                self.ttl_seconds,
                json.dumps(payload, ensure_ascii=False, default=str),
            )
            self.client.sadd(self.registry_key(faq_id), key)
        except Exception:  # noqa: BLE001 - 写缓存失败只影响加速效果
            logger.warning("FAQ cache write failed: %s", key, exc_info=True)

    def delete(self, key: str) -> None:
        try:
            self.client.delete(key)
        except Exception:  # noqa: BLE001
            logger.warning("FAQ cache delete failed: %s", key, exc_info=True)

    def invalidate(self, faq_id: uuid.UUID) -> None:
        """删除该 FAQ 登记过的全部缓存键，提交后调用。"""
        registry = self.registry_key(faq_id)
        try:
            keys = list(self.client.smembers(registry) or [])
            if keys:
                self.client.delete(*keys)
            self.client.delete(registry)
        except Exception:  # noqa: BLE001
            logger.warning("FAQ cache invalidate failed: %s", faq_id, exc_info=True)
