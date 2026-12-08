"""评测相关仓储：数据集、样本、任务、结果与人工复核的数据访问。

所有列表查询都把 workspace 下推到 SQL，再计算总数，避免计数泄露不可见对象。
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.infra.db.models.eval import (
    EvalDataset,
    EvalResult,
    EvalReview,
    EvalSample,
    EvalTask,
)


class EvalDatasetRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get(self, dataset_id: uuid.UUID) -> EvalDataset | None:
        return self.db.get(EvalDataset, dataset_id)

    def list(
        self,
        workspace_id: uuid.UUID,
        *,
        name: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[EvalDataset], int]:
        stmt: Select = select(EvalDataset).where(EvalDataset.workspace_id == workspace_id)
        if name:
            stmt = stmt.where(EvalDataset.name.ilike(f"%{name}%"))
        total = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = self.db.scalars(
            stmt.order_by(EvalDataset.updated_at.desc(), EvalDataset.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(rows), int(total)

    def add(self, dataset: EvalDataset) -> EvalDataset:
        self.db.add(dataset)
        self.db.flush()
        return dataset

    def delete(self, dataset: EvalDataset) -> None:
        self.db.delete(dataset)
        self.db.flush()


class EvalSampleRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get(self, sample_id: uuid.UUID) -> EvalSample | None:
        return self.db.get(EvalSample, sample_id)

    def list(
        self,
        dataset_id: uuid.UUID,
        *,
        question_type: str | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[EvalSample], int]:
        stmt: Select = select(EvalSample).where(EvalSample.dataset_id == dataset_id)
        if question_type:
            stmt = stmt.where(EvalSample.question_type == question_type)
        if status:
            stmt = stmt.where(EvalSample.status == status)
        total = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = self.db.scalars(
            stmt.order_by(EvalSample.created_at, EvalSample.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(rows), int(total)

    def list_active(self, dataset_id: uuid.UUID) -> list[EvalSample]:
        stmt = (
            select(EvalSample)
            .where(EvalSample.dataset_id == dataset_id, EvalSample.status == "active")
            .order_by(EvalSample.created_at, EvalSample.id)
        )
        return list(self.db.scalars(stmt))

    def count_active(self, dataset_id: uuid.UUID) -> int:
        stmt = select(func.count()).where(
            EvalSample.dataset_id == dataset_id, EvalSample.status == "active"
        )
        return int(self.db.scalar(stmt) or 0)

    def add(self, sample: EvalSample) -> EvalSample:
        self.db.add(sample)
        self.db.flush()
        return sample

    def add_many(self, samples: Sequence[EvalSample]) -> None:
        if not samples:
            return
        self.db.add_all(samples)
        self.db.flush()


class EvalTaskRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get(self, task_id: uuid.UUID) -> EvalTask | None:
        return self.db.get(EvalTask, task_id)

    def add(self, task: EvalTask) -> EvalTask:
        self.db.add(task)
        self.db.flush()
        return task

    def list(
        self,
        workspace_id: uuid.UUID,
        *,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[EvalTask], int]:
        stmt: Select = select(EvalTask).where(EvalTask.workspace_id == workspace_id)
        if status:
            stmt = stmt.where(EvalTask.status == status)
        total = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = self.db.scalars(
            stmt.order_by(EvalTask.created_at.desc(), EvalTask.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(rows), int(total)


class EvalResultRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get(self, result_id: uuid.UUID) -> EvalResult | None:
        return self.db.get(EvalResult, result_id)

    def get_by_task_sample(
        self, task_id: uuid.UUID, sample_id: uuid.UUID
    ) -> EvalResult | None:
        stmt = select(EvalResult).where(
            EvalResult.task_id == task_id, EvalResult.sample_id == sample_id
        )
        return self.db.scalar(stmt)

    def list_by_task(
        self, task_id: uuid.UUID, *, status: str | None = None
    ) -> list[EvalResult]:
        stmt: Select = select(EvalResult).where(EvalResult.task_id == task_id)
        if status:
            stmt = stmt.where(EvalResult.status == status)
        return list(self.db.scalars(stmt.order_by(EvalResult.created_at, EvalResult.id)))

    def add(self, result: EvalResult) -> EvalResult:
        self.db.add(result)
        self.db.flush()
        return result

    def add_many(self, results: Sequence[EvalResult]) -> None:
        if not results:
            return
        self.db.add_all(results)
        self.db.flush()


class EvalReviewRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def list_by_result(self, result_id: uuid.UUID) -> list[EvalReview]:
        stmt = (
            select(EvalReview)
            .where(EvalReview.result_id == result_id)
            .order_by(EvalReview.created_at)
        )
        return list(self.db.scalars(stmt))

    def add(self, review: EvalReview) -> EvalReview:
        self.db.add(review)
        self.db.flush()
        return review
