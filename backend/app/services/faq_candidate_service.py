"""FAQ 候选生成：从正常问答中批量发现高频问题。

先按规范化问法精确计数，再用已有 ``question_vec`` 做贪心语义归簇。
不调用 embedding 模型，不进入问答同步写路径，重复运行通过窗口键幂等 upsert。
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.domain.faq import (
    FaqCandidateStatus,
    is_eligible_qa_record,
    normalize_question,
    question_hash,
)
from app.infra.db.models.faq import FaqCandidate
from app.infra.db.models.qa import QaRecord
from app.infra.db.repositories.faq_repository import FaqRepository

logger = logging.getLogger(__name__)


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)


class FaqCandidateService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = FaqRepository(db)

    def generate(self, window_start: datetime | None = None) -> int:
        start = window_start or self._default_window_start()
        records = list(
            self.db.scalars(
                select(QaRecord).where(
                    QaRecord.created_at >= start,
                    QaRecord.answer_status == "completed",
                )
            )
        )
        eligible = [
            record
            for record in records
            if is_eligible_qa_record(
                answer_status=record.answer_status, reasons=record.reasons
            )
        ]

        groups: dict[tuple[Any, str], list[QaRecord]] = {}
        for record in eligible:
            groups.setdefault((record.workspace_id, record.sensitivity), []).append(record)

        touched = 0
        for (workspace_id, sensitivity), members in groups.items():
            clusters = self._cluster_members(members)
            for cluster in clusters:
                if len(cluster) < settings.faq_min_hit_count:
                    continue
                representative = max(
                    cluster,
                    key=lambda item: item.finished_at or item.created_at or datetime.min.replace(tzinfo=timezone.utc),
                )
                normalized = normalize_question(representative.question)
                key = question_hash(normalized)
                existing = self.repo.find_candidate_by_key(
                    workspace_id, sensitivity, start, key
                )
                if existing is None:
                    candidate = FaqCandidate(
                        workspace_id=workspace_id,
                        sensitivity=sensitivity,
                        window_start=start,
                        representative_question=representative.question,
                        representative_hash=key,
                        question_vec=representative.question_vec,
                        answer=representative.answer,
                        sources=list(representative.sources or []),
                        hit_count=len(cluster),
                        dislike_count=0,
                        status=FaqCandidateStatus.DRAFT.value,
                        first_seen_at=min(
                            item.created_at for item in cluster if item.created_at is not None
                        ),
                        last_seen_at=max(
                            item.finished_at or item.created_at
                            for item in cluster
                            if (item.finished_at or item.created_at) is not None
                        ),
                    )
                    self.repo.add_candidate(candidate)
                else:
                    existing.hit_count = len(cluster)
                    existing.question_vec = representative.question_vec
                    existing.answer = representative.answer
                    existing.sources = list(representative.sources or [])
                    existing.last_seen_at = max(
                        item.finished_at or item.created_at
                        for item in cluster
                        if (item.finished_at or item.created_at) is not None
                    )
                touched += 1
        self.db.commit()
        logger.info("FAQ candidate generation touched %s candidates", touched)
        return touched

    def _default_window_start(self) -> datetime:
        now = datetime.now(timezone.utc)
        return (now - timedelta(days=settings.faq_window_days)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )

    def _cluster_members(self, members: list[QaRecord]) -> list[list[QaRecord]]:
        exact: dict[str, list[QaRecord]] = {}
        for record in members:
            key = question_hash(normalize_question(record.question))
            exact.setdefault(key, []).append(record)

        clusters: list[list[QaRecord]] = []
        remaining: list[QaRecord] = []
        for key, group in exact.items():
            if len(group) >= settings.faq_min_hit_count:
                clusters.append(group)
            else:
                remaining.extend(group)

        threshold = settings.faq_cluster_similarity
        for record in remaining:
            vec = record.question_vec
            if vec is None:
                continue
            best: list[QaRecord] | None = None
            best_score = 0.0
            for cluster in clusters:
                representative = cluster[0]
                if representative.question_vec is None:
                    continue
                score = cosine_similarity(list(vec), list(representative.question_vec))
                if score >= threshold and score > best_score:
                    best = cluster
                    best_score = score
            if best is None:
                clusters.append([record])
            else:
                best.append(record)
        return clusters
