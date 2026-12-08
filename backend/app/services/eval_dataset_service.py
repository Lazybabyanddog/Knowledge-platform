"""评测数据集与样本管理服务。

样本编辑即提升数据集版本：历史评测任务按创建时引用的 dataset_version 归因，
后续再改样本不会污染既有任务的统计口径。
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.deps import Principal
from app.core.exceptions import BadRequestError, NotFoundError
from app.domain.enums import (
    AuditAction,
    EvalQuestionType,
    EvalRiskLevel,
    EvalSampleSource,
    EvalSampleStatus,
)
from app.infra.db.models import EvalDataset, EvalSample, QaRecord
from app.infra.db.repositories import EvalDatasetRepository, EvalSampleRepository
from app.schemas.eval import (
    EvalBackfillRequest,
    EvalDatasetCreateRequest,
    EvalDatasetItem,
    EvalDatasetUpdateRequest,
    EvalImportErrorItem,
    EvalImportResponse,
    EvalSampleCreateRequest,
    EvalSampleItem,
    EvalSampleUpdateRequest,
)
from app.services.audit_service import AuditService

_QUESTION_TYPES: frozenset[str] = frozenset(item.value for item in EvalQuestionType)
_RISK_LEVELS: frozenset[str] = frozenset(item.value for item in EvalRiskLevel)


def _dataset_item(dataset: EvalDataset) -> EvalDatasetItem:
    return EvalDatasetItem(
        id=str(dataset.id),
        name=dataset.name,
        description=dataset.description,
        version=dataset.version,
        sample_count=dataset.sample_count,
        created_at=dataset.created_at,
    )


def _sample_item(sample: EvalSample) -> EvalSampleItem:
    return EvalSampleItem(
        id=str(sample.id),
        dataset_id=str(sample.dataset_id),
        question=sample.question,
        question_type=sample.question_type,
        reference=sample.reference,
        reference_complete=sample.reference_complete,
        risk_level=sample.risk_level,
        doc_scope=dict(sample.doc_scope or {}),
        source=sample.source,
        status=sample.status,
        created_at=sample.created_at,
    )


def _normalize_answer(
    question_type: str, reference: str | None, reference_complete: bool
) -> tuple[str | None, bool]:
    """按问题类型归一标准答案：

    - 无答案问题：标准答案必须为空，且不参与 context_recall / answer_correctness 统计。
    - 其它问题：标准答案必填；是否完整由调用方标注。
    """
    if question_type == EvalQuestionType.NO_ANSWER.value:
        return None, False
    text = (reference or "").strip()
    if not text:
        raise BadRequestError("非无答案问题的标准答案不能为空")
    return text, reference_complete


class EvalDatasetService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.datasets = EvalDatasetRepository(db)
        self.samples = EvalSampleRepository(db)
        self.audit = AuditService(db)

    # ---------------- 数据集 ----------------

    def list_datasets(
        self,
        principal: Principal,
        *,
        name: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[EvalDatasetItem], int]:
        rows, total = self.datasets.list(
            principal.user.workspace_id, name=name, page=page, page_size=page_size
        )
        return [_dataset_item(row) for row in rows], total

    def create_dataset(
        self,
        principal: Principal,
        payload: EvalDatasetCreateRequest,
        *,
        ip: str | None = None,
    ) -> EvalDatasetItem:
        dataset = EvalDataset(
            workspace_id=principal.user.workspace_id,
            name=payload.name,
            description=payload.description,
            version=1,
            sample_count=0,
            created_by=principal.user_id,
        )
        self.datasets.add(dataset)
        self.audit.record(
            AuditAction.EVAL_DATASET_CREATE,
            actor=principal.user,
            workspace_id=principal.user.workspace_id,
            object_type="eval_dataset",
            object_id=dataset.id,
            after={"name": dataset.name},
            ip=ip,
        )
        self.db.commit()
        return _dataset_item(dataset)

    def get_dataset(self, principal: Principal, dataset_id: uuid.UUID) -> EvalDatasetItem:
        return _dataset_item(self._dataset_or_404(principal, dataset_id))

    def update_dataset(
        self,
        principal: Principal,
        dataset_id: uuid.UUID,
        payload: EvalDatasetUpdateRequest,
        *,
        ip: str | None = None,
    ) -> EvalDatasetItem:
        dataset = self._dataset_or_404(principal, dataset_id)
        before = {"name": dataset.name, "description": dataset.description}
        if payload.name is not None:
            dataset.name = payload.name
        if payload.description is not None:
            dataset.description = payload.description
        self.audit.record(
            AuditAction.EVAL_DATASET_UPDATE,
            actor=principal.user,
            workspace_id=principal.user.workspace_id,
            object_type="eval_dataset",
            object_id=dataset.id,
            before=before,
            after={"name": dataset.name, "description": dataset.description},
            ip=ip,
        )
        self.db.commit()
        return _dataset_item(dataset)

    def delete_dataset(
        self, principal: Principal, dataset_id: uuid.UUID, *, ip: str | None = None
    ) -> None:
        dataset = self._dataset_or_404(principal, dataset_id)
        self.audit.record(
            AuditAction.EVAL_DATASET_DELETE,
            actor=principal.user,
            workspace_id=principal.user.workspace_id,
            object_type="eval_dataset",
            object_id=dataset.id,
            before={"name": dataset.name, "version": dataset.version},
            ip=ip,
        )
        self.datasets.delete(dataset)
        self.db.commit()

    # ---------------- 样本 ----------------

    def list_samples(
        self,
        principal: Principal,
        dataset_id: uuid.UUID,
        *,
        question_type: str | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[EvalSampleItem], int]:
        dataset = self._dataset_or_404(principal, dataset_id)
        rows, total = self.samples.list(
            dataset.id,
            question_type=question_type,
            status=status,
            page=page,
            page_size=page_size,
        )
        return [_sample_item(row) for row in rows], total

    def add_sample(
        self,
        principal: Principal,
        dataset_id: uuid.UUID,
        payload: EvalSampleCreateRequest,
        *,
        ip: str | None = None,
    ) -> EvalSampleItem:
        dataset = self._dataset_or_404(principal, dataset_id)
        question_type = payload.question_type.value
        reference, reference_complete = _normalize_answer(
            question_type, payload.reference, payload.reference_complete
        )
        sample = EvalSample(
            dataset_id=dataset.id,
            workspace_id=principal.user.workspace_id,
            question=payload.question.strip(),
            question_type=question_type,
            reference=reference,
            reference_complete=reference_complete,
            risk_level=payload.risk_level.value,
            doc_scope=payload.doc_scope,
            source=EvalSampleSource.MANUAL.value,
            status=EvalSampleStatus.ACTIVE.value,
            created_by=principal.user_id,
        )
        self.samples.add(sample)
        self._bump_version(dataset)
        self.audit.record(
            AuditAction.EVAL_SAMPLE_ADD,
            actor=principal.user,
            workspace_id=principal.user.workspace_id,
            object_type="eval_sample",
            object_id=sample.id,
            after={"dataset_id": str(dataset.id), "question_type": question_type},
            ip=ip,
        )
        self.db.commit()
        return _sample_item(sample)

    def update_sample(
        self,
        principal: Principal,
        dataset_id: uuid.UUID,
        sample_id: uuid.UUID,
        payload: EvalSampleUpdateRequest,
        *,
        ip: str | None = None,
    ) -> EvalSampleItem:
        dataset = self._dataset_or_404(principal, dataset_id)
        sample = self._sample_or_404(dataset, sample_id)

        question_type = (
            payload.question_type.value if payload.question_type is not None else sample.question_type
        )
        reference = payload.reference if payload.reference is not None else sample.reference
        reference_complete = (
            payload.reference_complete
            if payload.reference_complete is not None
            else sample.reference_complete
        )
        reference, reference_complete = _normalize_answer(
            question_type, reference, reference_complete
        )

        if payload.question is not None:
            sample.question = payload.question.strip()
        sample.question_type = question_type
        sample.reference = reference
        sample.reference_complete = reference_complete
        if payload.risk_level is not None:
            sample.risk_level = payload.risk_level.value
        if payload.doc_scope is not None:
            sample.doc_scope = payload.doc_scope
        if payload.status is not None:
            sample.status = payload.status

        self._bump_version(dataset)
        self.db.commit()
        return _sample_item(sample)

    def import_rows(
        self,
        principal: Principal,
        dataset_id: uuid.UUID,
        rows: list[dict[str, Any]],
        *,
        ip: str | None = None,
    ) -> EvalImportResponse:
        """批量导入；逐条校验，非法行汇总返回而不影响合法行入库。"""
        dataset = self._dataset_or_404(principal, dataset_id)
        errors: list[EvalImportErrorItem] = []
        created = 0
        for index, row in enumerate(rows, start=1):
            try:
                sample = self._build_sample_from_row(principal, dataset, row)
            except BadRequestError as exc:
                errors.append(EvalImportErrorItem(row_index=index, message=exc.message))
                continue
            self.samples.add(sample)
            created += 1

        if created:
            self._bump_version(dataset)
            self.audit.record(
                AuditAction.EVAL_SAMPLE_IMPORT,
                actor=principal.user,
                workspace_id=principal.user.workspace_id,
                object_type="eval_dataset",
                object_id=dataset.id,
                after={"created": created, "errors": len(errors)},
                ip=ip,
            )
            self.db.commit()
        return EvalImportResponse(created=created, errors=errors)

    def backfill_from_qa(
        self,
        principal: Principal,
        dataset_id: uuid.UUID,
        payload: EvalBackfillRequest,
        *,
        ip: str | None = None,
    ) -> EvalSampleItem:
        dataset = self._dataset_or_404(principal, dataset_id)
        record = self.db.get(QaRecord, payload.qa_record_id)
        if record is None or record.workspace_id != principal.user.workspace_id:
            raise NotFoundError("问答记录不存在")

        question_type = payload.question_type.value
        reference, reference_complete = _normalize_answer(
            question_type, payload.reference, True
        )
        sample = EvalSample(
            dataset_id=dataset.id,
            workspace_id=principal.user.workspace_id,
            question=record.question,
            question_type=question_type,
            reference=reference,
            reference_complete=reference_complete,
            risk_level=payload.risk_level.value,
            doc_scope={},
            source=EvalSampleSource.QA_RECORD.value,
            source_ref={"qa_record_id": str(record.id)},
            status=EvalSampleStatus.ACTIVE.value,
            created_by=principal.user_id,
        )
        self.samples.add(sample)
        self._bump_version(dataset)
        self.audit.record(
            AuditAction.EVAL_SAMPLE_ADD,
            actor=principal.user,
            workspace_id=principal.user.workspace_id,
            object_type="eval_sample",
            object_id=sample.id,
            after={"dataset_id": str(dataset.id), "source": "qa_record"},
            ip=ip,
        )
        self.db.commit()
        return _sample_item(sample)

    # ---------------- 内部 ----------------

    def _build_sample_from_row(
        self, principal: Principal, dataset: EvalDataset, row: dict[str, Any]
    ) -> EvalSample:
        if not isinstance(row, dict):
            raise BadRequestError("行数据必须是对象")
        question = str(row.get("question") or "").strip()
        if not question:
            raise BadRequestError("question 不能为空")
        question_type = str(row.get("question_type") or "").strip()
        if question_type not in _QUESTION_TYPES:
            raise BadRequestError(f"question_type 非法: {question_type or '(空)'}")
        risk_level = str(row.get("risk_level") or EvalRiskLevel.MEDIUM.value).strip()
        if risk_level not in _RISK_LEVELS:
            raise BadRequestError(f"risk_level 非法: {risk_level}")
        reference, reference_complete = _normalize_answer(
            question_type,
            row.get("reference"),
            bool(row.get("reference_complete", True)),
        )
        doc_scope = row.get("doc_scope") or {}
        if not isinstance(doc_scope, dict):
            raise BadRequestError("doc_scope 必须是对象")
        return EvalSample(
            dataset_id=dataset.id,
            workspace_id=principal.user.workspace_id,
            question=question,
            question_type=question_type,
            reference=reference,
            reference_complete=reference_complete,
            risk_level=risk_level,
            doc_scope=doc_scope,
            source=EvalSampleSource.IMPORT.value,
            status=EvalSampleStatus.ACTIVE.value,
            created_by=principal.user_id,
        )

    def _bump_version(self, dataset: EvalDataset) -> None:
        dataset.version = int(dataset.version) + 1
        self.db.flush()
        dataset.sample_count = self.samples.count_active(dataset.id)
        self.db.flush()

    def _dataset_or_404(self, principal: Principal, dataset_id: uuid.UUID) -> EvalDataset:
        dataset = self.datasets.get(dataset_id)
        if dataset is None or dataset.workspace_id != principal.user.workspace_id:
            raise NotFoundError("评测数据集不存在")
        return dataset

    def _sample_or_404(self, dataset: EvalDataset, sample_id: uuid.UUID) -> EvalSample:
        sample = self.samples.get(sample_id)
        if sample is None or sample.dataset_id != dataset.id:
            raise NotFoundError("评测样本不存在")
        return sample
