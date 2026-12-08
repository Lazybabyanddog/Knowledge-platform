"""人工复核：入队判定、四维评分、一票否决、错误归因与高价值样本回流。"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.deps import Principal
from app.core.exceptions import BadRequestError, NotFoundError
from app.domain.enums import (
    AuditAction,
    EvalErrorType,
    EvalQuestionType,
    EvalResultStatus,
    EvalReviewStatus,
    EvalSampleSource,
    EvalSampleStatus,
)
from app.infra.db.models import EvalDataset, EvalResult, EvalReview, EvalSample
from app.infra.db.repositories import (
    EvalDatasetRepository,
    EvalResultRepository,
    EvalReviewRepository,
    EvalSampleRepository,
)
from app.infra.db.session import SessionLocal
from app.schemas.eval import EvalReviewSubmitRequest
from app.services.audit_service import AuditService
from app.services.eval_executor import EvalRunConfig

_SCORE_KEYS = frozenset({"correctness", "completeness", "relevance", "usability"})
_ERROR_TYPES = frozenset(item.value for item in EvalErrorType)
_PASS_TOTAL = 6


class EvalReviewService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.results = EvalResultRepository(db)
        self.reviews = EvalReviewRepository(db)
        self.samples = EvalSampleRepository(db)
        self.datasets = EvalDatasetRepository(db)
        self.audit = AuditService(db)

    # ---------------- 入队（任务完成时调用） ----------------

    def assign_queue(self, results: list[EvalResult], config: EvalRunConfig) -> None:
        """命中任一条件即入人工复核：低分 faithfulness、无答案作答、高风险样本。"""
        for result in results:
            if result.status != EvalResultStatus.SUCCEEDED.value:
                continue
            scores = result.scores or {}
            faithfulness = scores.get("faithfulness")
            low_faithfulness = isinstance(faithfulness, (int, float)) and float(
                faithfulness
            ) < config.review_threshold
            no_answer_miss = (
                result.question_type == EvalQuestionType.NO_ANSWER.value
                and scores.get("no_answer_correct") == 0.0
            )
            high_risk = result.risk_level == "high"

            if low_faithfulness or no_answer_miss or high_risk:
                result.review_status = EvalReviewStatus.PENDING.value
                result.review_priority = (
                    "high" if (high_risk or no_answer_miss) else "medium"
                )
            else:
                result.review_status = EvalReviewStatus.PASSED.value
                result.review_priority = "low"

    # ---------------- 队列查询 ----------------

    def list_queue(
        self,
        principal: Principal,
        *,
        status: str | None = None,
        priority: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[EvalResult], int]:
        statuses = (
            [status]
            if status
            else [EvalReviewStatus.PENDING.value, EvalReviewStatus.IN_REVIEW.value]
        )
        stmt: Select = select(EvalResult).where(
            EvalResult.workspace_id == principal.user.workspace_id,
            EvalResult.review_status.in_(statuses),
        )
        if priority:
            stmt = stmt.where(EvalResult.review_priority == priority)
        total = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = self.db.scalars(
            stmt.order_by(EvalResult.review_priority, EvalResult.created_at)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(rows), int(total)

    def get_detail(
        self, principal: Principal, result_id: uuid.UUID
    ) -> tuple[EvalResult, list[EvalReview]]:
        result = self._result_or_404(principal, result_id)
        return result, self.reviews.list_by_result(result_id)

    # ---------------- 提交复核 ----------------

    def submit_review(
        self,
        principal: Principal,
        result_id: uuid.UUID,
        payload: EvalReviewSubmitRequest,
        *,
        ip: str | None = None,
    ) -> tuple[EvalReview, bool]:
        result = self._result_or_404(principal, result_id)
        scores = self._validate_scores(payload.human_scores)
        total = sum(scores.values())
        error_types = self._validate_error_types(payload.error_types)

        # 一票否决优先于总分
        if payload.veto:
            verdict = EvalReviewStatus.FAILED.value
        elif total >= _PASS_TOTAL:
            verdict = EvalReviewStatus.PASSED.value
        else:
            verdict = EvalReviewStatus.FAILED.value

        reviewer_name = getattr(principal.user, "display_name", None) or getattr(
            principal.user, "username", None
        )
        review = EvalReview(
            result_id=result.id,
            reviewer_id=principal.user_id,
            reviewer_name=reviewer_name,
            human_scores=scores,
            total_score=total,
            veto=payload.veto,
            error_types=error_types,
            verdict=verdict,
            reason=payload.reason,
        )
        self.reviews.add(review)
        result.review_status = verdict

        promoted = False
        if verdict == EvalReviewStatus.PASSED.value and payload.promote_to_dataset:
            if payload.target_dataset_id is None:
                raise BadRequestError("回流数据集时必须指定目标数据集")
            promoted = self._promote(result, payload.target_dataset_id, principal)

        self.audit.record(
            AuditAction.EVAL_REVIEW_SUBMIT,
            actor=principal.user,
            workspace_id=principal.user.workspace_id,
            object_type="eval_result",
            object_id=result.id,
            after={"verdict": verdict, "total_score": total, "veto": payload.veto},
            ip=ip,
        )
        self.db.commit()
        return review, promoted

    # ---------------- 内部 ----------------

    def _promote(
        self, result: EvalResult, target_dataset_id: uuid.UUID, principal: Principal
    ) -> bool:
        dataset = self.datasets.get(target_dataset_id)
        if dataset is None or dataset.workspace_id != principal.user.workspace_id:
            raise NotFoundError("目标评测数据集不存在")
        sample = EvalSample(
            dataset_id=dataset.id,
            workspace_id=principal.user.workspace_id,
            question=result.question,
            question_type=result.question_type,
            reference=result.reference,
            reference_complete=result.reference_complete,
            risk_level=result.risk_level,
            doc_scope={},
            source=EvalSampleSource.REVIEW.value,
            source_ref={"eval_result_id": str(result.id), "task_id": str(result.task_id)},
            status=EvalSampleStatus.ACTIVE.value,
            created_by=principal.user_id,
        )
        self.samples.add(sample)
        dataset.version = int(dataset.version) + 1
        self.db.flush()
        dataset.sample_count = self.samples.count_active(dataset.id)
        return True

    def _validate_scores(self, raw: dict[str, int]) -> dict[str, int]:
        if not raw:
            raise BadRequestError("四维评分不能为空")
        unknown = set(raw) - _SCORE_KEYS
        if unknown:
            raise BadRequestError(f"未知评分维度: {', '.join(unknown)}")
        cleaned: dict[str, int] = {}
        for key in _SCORE_KEYS:
            value = raw.get(key, 0)
            if not isinstance(value, int) or value < 0 or value > 2:
                raise BadRequestError(f"维度 {key} 的分数必须是 0-2 的整数")
            cleaned[key] = value
        return cleaned

    @staticmethod
    def _validate_error_types(raw: list[str]) -> list[str]:
        unknown = set(raw) - _ERROR_TYPES
        if unknown:
            raise BadRequestError(f"未知错误类型: {', '.join(unknown)}")
        return list(raw)

    def _result_or_404(self, principal: Principal, result_id: uuid.UUID) -> EvalResult:
        result = self.results.get(result_id)
        if result is None or result.workspace_id != principal.user.workspace_id:
            raise NotFoundError("评测结果不存在")
        return result


def assign_review_queue_by_task(task_id: uuid.UUID, config: EvalRunConfig) -> None:
    """独立会话内为某任务的结果分配复核队列（供任务收尾调用）。"""
    session = SessionLocal()
    try:
        results = EvalResultRepository(session).list_by_task(task_id)
        EvalReviewService(session).assign_queue(results, config)
        session.commit()
    finally:
        session.close()
