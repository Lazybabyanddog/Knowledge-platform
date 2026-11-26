"""FAQ 仓储：候选、条目、别名、命中日志与来源关联的数据访问。

所有列表查询都先把 workspace 与密级下推到 SQL，再计算总数，
避免通过计数泄露不可见对象。
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from datetime import datetime

from sqlalchemy import Select, delete, func, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.infra.db.models.faq import (
    FaqAlias,
    FaqCandidate,
    FaqEntry,
    FaqHitLog,
    FaqSourceDocument,
)


class FaqRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    # ---------------- 通用写入 ----------------

    def _save(self, entity):  # noqa: ANN001, ANN202
        self.db.add(entity)
        self.db.flush()
        return entity

    # ---------------- FAQ 条目 ----------------

    def get_entry(
        self, faq_id: uuid.UUID, workspace_id: uuid.UUID, sensitivities: Sequence[str]
    ) -> FaqEntry | None:
        stmt = select(FaqEntry).where(
            FaqEntry.id == faq_id,
            FaqEntry.workspace_id == workspace_id,
            FaqEntry.sensitivity.in_(sensitivities),
        )
        return self.db.scalar(stmt)

    def get_published_entry(
        self, faq_id: uuid.UUID, workspace_id: uuid.UUID, sensitivities: Sequence[str]
    ) -> FaqEntry | None:
        stmt = select(FaqEntry).where(
            FaqEntry.id == faq_id,
            FaqEntry.workspace_id == workspace_id,
            FaqEntry.sensitivity.in_(sensitivities),
            FaqEntry.status == "published",
        )
        return self.db.scalar(stmt)

    def list_entries(
        self,
        workspace_id: uuid.UUID,
        sensitivities: Sequence[str],
        *,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[FaqEntry], int]:
        stmt: Select = select(FaqEntry).where(
            FaqEntry.workspace_id == workspace_id,
            FaqEntry.sensitivity.in_(sensitivities),
        )
        if status:
            stmt = stmt.where(FaqEntry.status == status)

        total = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = self.db.scalars(
            stmt.order_by(FaqEntry.updated_at.desc(), FaqEntry.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(rows), int(total)

    def add_entry(self, entry: FaqEntry) -> FaqEntry:
        return self._save(entry)

    def add_source_documents(
        self, faq_id: uuid.UUID, document_ids: Iterable[uuid.UUID]
    ) -> None:
        rows = [
            {"faq_id": faq_id, "document_id": document_id} for document_id in document_ids
        ]
        if not rows:
            return
        stmt = postgresql.insert(FaqSourceDocument).values(rows)
        stmt = stmt.on_conflict_do_nothing(index_elements=["faq_id", "document_id"])
        self.db.execute(stmt)

    def replace_source_documents(
        self, faq_id: uuid.UUID, document_ids: Iterable[uuid.UUID]
    ) -> None:
        self.db.execute(delete(FaqSourceDocument).where(FaqSourceDocument.faq_id == faq_id))
        self.add_source_documents(faq_id, document_ids)

    def list_entries_for_document(self, document_id: uuid.UUID) -> list[FaqEntry]:
        stmt = (
            select(FaqEntry)
            .join(FaqSourceDocument, FaqSourceDocument.faq_id == FaqEntry.id)
            .where(FaqSourceDocument.document_id == document_id)
        )
        return list(self.db.scalars(stmt))

    # ---------------- 别名与匹配 ----------------

    def get_alias(self, alias_id: uuid.UUID, workspace_id: uuid.UUID) -> FaqAlias | None:
        stmt = select(FaqAlias).where(
            FaqAlias.id == alias_id, FaqAlias.workspace_id == workspace_id
        )
        return self.db.scalar(stmt)

    def find_alias_by_scope_and_hash(
        self, workspace_id: uuid.UUID, sensitivity: str, question_hash: str
    ) -> FaqAlias | None:
        stmt = select(FaqAlias).where(
            FaqAlias.workspace_id == workspace_id,
            FaqAlias.sensitivity == sensitivity,
            FaqAlias.question_hash == question_hash,
        )
        return self.db.scalar(stmt)

    def find_exact_alias(
        self, workspace_id: uuid.UUID, sensitivities: Sequence[str], question_hash: str
    ) -> FaqAlias | None:
        stmt = (
            select(FaqAlias)
            .join(FaqEntry, FaqEntry.id == FaqAlias.faq_id)
            .where(
                FaqAlias.workspace_id == workspace_id,
                FaqAlias.sensitivity.in_(sensitivities),
                FaqAlias.question_hash == question_hash,
                FaqEntry.status == "published",
            )
            .order_by(FaqAlias.created_at.desc())
            .limit(1)
        )
        return self.db.scalar(stmt)

    def find_nearest_alias(
        self,
        workspace_id: uuid.UUID,
        sensitivities: Sequence[str],
        vector: list[float],
        max_distance: float,
    ) -> FaqAlias | None:
        distance = FaqAlias.question_vec.cosine_distance(vector).label("distance")
        stmt = (
            select(FaqAlias, distance)
            .join(FaqEntry, FaqEntry.id == FaqAlias.faq_id)
            .where(
                FaqAlias.workspace_id == workspace_id,
                FaqAlias.sensitivity.in_(sensitivities),
                FaqAlias.question_vec.isnot(None),
                FaqEntry.status == "published",
            )
            .order_by(distance)
            .limit(1)
        )
        row = self.db.execute(stmt).first()
        if row is None:
            return None
        alias, dist = row
        return alias if dist is not None and float(dist) <= max_distance else None

    def list_aliases(self, faq_id: uuid.UUID) -> list[FaqAlias]:
        stmt = select(FaqAlias).where(FaqAlias.faq_id == faq_id).order_by(FaqAlias.created_at)
        return list(self.db.scalars(stmt))

    def add_alias(self, alias: FaqAlias) -> FaqAlias:
        return self._save(alias)

    def delete_alias(self, alias: FaqAlias) -> None:
        self.db.delete(alias)
        self.db.flush()

    # ---------------- 候选 ----------------

    def get_candidate(
        self, candidate_id: uuid.UUID, workspace_id: uuid.UUID, sensitivities: Sequence[str]
    ) -> FaqCandidate | None:
        stmt = select(FaqCandidate).where(
            FaqCandidate.id == candidate_id,
            FaqCandidate.workspace_id == workspace_id,
            FaqCandidate.sensitivity.in_(sensitivities),
        )
        return self.db.scalar(stmt)

    def list_candidates(
        self,
        workspace_id: uuid.UUID,
        sensitivities: Sequence[str],
        *,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[FaqCandidate], int]:
        stmt: Select = select(FaqCandidate).where(
            FaqCandidate.workspace_id == workspace_id,
            FaqCandidate.sensitivity.in_(sensitivities),
        )
        if status:
            stmt = stmt.where(FaqCandidate.status == status)

        total = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = self.db.scalars(
            stmt.order_by(FaqCandidate.last_seen_at.desc(), FaqCandidate.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(rows), int(total)

    def find_candidate_by_key(
        self,
        workspace_id: uuid.UUID,
        sensitivity: str,
        window_start: datetime,
        representative_hash: str,
    ) -> FaqCandidate | None:
        stmt = select(FaqCandidate).where(
            FaqCandidate.workspace_id == workspace_id,
            FaqCandidate.sensitivity == sensitivity,
            FaqCandidate.window_start == window_start,
            FaqCandidate.representative_hash == representative_hash,
        )
        return self.db.scalar(stmt)

    def find_nearest_candidate(
        self,
        workspace_id: uuid.UUID,
        sensitivity: str,
        window_start: datetime,
        vector: list[float],
        max_distance: float,
    ) -> FaqCandidate | None:
        distance = FaqCandidate.question_vec.cosine_distance(vector).label("distance")
        stmt = (
            select(FaqCandidate, distance)
            .where(
                FaqCandidate.workspace_id == workspace_id,
                FaqCandidate.sensitivity == sensitivity,
                FaqCandidate.window_start == window_start,
                FaqCandidate.question_vec.isnot(None),
                FaqCandidate.status == "draft",
            )
            .order_by(distance)
            .limit(1)
        )
        row = self.db.execute(stmt).first()
        if row is None:
            return None
        candidate, dist = row
        return candidate if dist is not None and float(dist) <= max_distance else None

    def add_candidate(self, candidate: FaqCandidate) -> FaqCandidate:
        return self._save(candidate)

    # ---------------- 命中日志 ----------------

    def add_hit_log(self, log: FaqHitLog) -> FaqHitLog:
        return self._save(log)

    def list_hit_logs(
        self,
        faq_id: uuid.UUID,
        workspace_id: uuid.UUID,
        sensitivities: Sequence[str],
        *,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[FaqHitLog], int]:
        stmt: Select = (
            select(FaqHitLog)
            .join(FaqEntry, FaqEntry.id == FaqHitLog.faq_id)
            .where(
                FaqHitLog.faq_id == faq_id,
                FaqHitLog.workspace_id == workspace_id,
                FaqHitLog.workspace_id == FaqEntry.workspace_id,
                FaqEntry.sensitivity.in_(sensitivities),
            )
        )
        total = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = self.db.scalars(
            stmt.order_by(FaqHitLog.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(rows), int(total)
