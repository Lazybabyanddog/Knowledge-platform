"""评测任务编排：创建、执行（两阶段）、取消与仅重跑失败样本。

后台执行沿用 ``parse_task`` 模式：Redis 锁 ``eval:run:{id}`` + ``stats.attempt`` 防旧覆盖 +
心跳隐含在阶段推进中。阶段 1 执行问答，阶段 2 计算指标，收尾时聚合统计并分配人工复核队列。
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import Principal
from app.core.exceptions import BadRequestError, NotFoundError
from app.domain.enums import AuditAction, EvalResultStatus, EvalTaskStatus
from app.domain.state_machines import EVAL_TASK
from app.infra.cache.redis_client import get_redis
from app.infra.db.models import EvalDataset, EvalTask
from app.infra.db.repositories import (
    EvalDatasetRepository,
    EvalResultRepository,
    EvalTaskRepository,
)
from app.infra.db.session import SessionLocal
from app.infra.llm.prompts import ASK_SYSTEM_PROMPT_VERSION
from app.schemas.eval import EvalTaskCreateRequest, EvalTaskItem
from app.services.audit_service import AuditService
from app.services.eval_executor import EvalExecutorService, EvalRunConfig
from app.services.eval_metrics import EvalMetricsService
from app.services.eval_review_service import EvalReviewService
from app.services.eval_stats import aggregate_results, compare_tasks

_DEFAULT_METRICS = [
    "faithfulness",
    "context_precision",
    "context_recall",
    "answer_correctness",
    "answer_relevancy",
]


def task_item(task: EvalTask) -> EvalTaskItem:
    return EvalTaskItem(
        id=str(task.id),
        dataset_id=str(task.dataset_id) if task.dataset_id else None,
        dataset_version=task.dataset_version,
        name=task.name,
        status=task.status,
        config_snapshot=dict(task.config_snapshot or {}),
        stats=dict(task.stats or {}),
        error_message=task.error_message,
        created_at=task.created_at,
    )


class EvalTaskService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.tasks = EvalTaskRepository(db)
        self.datasets = EvalDatasetRepository(db)
        self.results = EvalResultRepository(db)
        self.audit = AuditService(db)

    # ---------------- 创建与查询 ----------------

    def create_task(
        self,
        principal: Principal,
        payload: EvalTaskCreateRequest,
        *,
        ip: str | None = None,
    ) -> EvalTaskItem:
        dataset = self.datasets.get(payload.dataset_id)
        if dataset is None or dataset.workspace_id != principal.user.workspace_id:
            raise NotFoundError("评测数据集不存在")

        task = EvalTask(
            workspace_id=principal.user.workspace_id,
            dataset_id=dataset.id,
            dataset_version=dataset.version,
            name=payload.name,
            status=EvalTaskStatus.PENDING.value,
            config_snapshot=_build_snapshot(payload),
            stats={"attempt": 0},
            created_by=principal.user_id,
        )
        self.tasks.add(task)
        self.audit.record(
            AuditAction.EVAL_TASK_CREATE,
            actor=principal.user,
            workspace_id=principal.user.workspace_id,
            object_type="eval_task",
            object_id=task.id,
            after={"dataset_id": str(dataset.id), "dataset_version": dataset.version},
            ip=ip,
        )
        self.db.commit()
        _enqueue(str(task.id))
        return task_item(task)

    def list_tasks(
        self,
        principal: Principal,
        *,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[EvalTaskItem], int]:
        rows, total = self.tasks.list(
            principal.user.workspace_id, status=status, page=page, page_size=page_size
        )
        return [task_item(row) for row in rows], total

    def get_task(self, principal: Principal, task_id: uuid.UUID) -> EvalTaskItem:
        return task_item(self._task_or_404(principal, task_id))

    def cancel_task(
        self, principal: Principal, task_id: uuid.UUID, *, ip: str | None = None
    ) -> EvalTaskItem:
        task = self._task_or_404(principal, task_id)
        EVAL_TASK.ensure(task.status, EvalTaskStatus.CANCELLED.value)
        task.status = EvalTaskStatus.CANCELLED.value
        self.db.commit()
        return task_item(task)

    def rerun_failed(
        self, principal: Principal, task_id: uuid.UUID, *, ip: str | None = None
    ) -> EvalTaskItem:
        task = self._task_or_404(principal, task_id)
        if task.status == EvalTaskStatus.RUNNING.value:
            raise BadRequestError("任务运行中，完成后才能重跑失败样本")
        reset = 0
        for result in self.results.list_by_task(task.id):
            if result.status == EvalResultStatus.FAILED.value:
                result.status = EvalResultStatus.PENDING.value
                result.failure_reason = None
                reset += 1
        EVAL_TASK.ensure(task.status, EvalTaskStatus.PENDING.value)
        task.status = EvalTaskStatus.PENDING.value
        self.audit.record(
            AuditAction.EVAL_TASK_RERUN,
            actor=principal.user,
            workspace_id=principal.user.workspace_id,
            object_type="eval_task",
            object_id=task.id,
            after={"reset_failed": reset},
            ip=ip,
        )
        self.db.commit()
        _enqueue(str(task.id))
        return task_item(task)

    def compare(
        self, principal: Principal, base_task_id: uuid.UUID, candidate_task_id: uuid.UUID
    ) -> dict[str, Any]:
        base = self._task_or_404(principal, base_task_id)
        candidate = self._task_or_404(principal, candidate_task_id)
        base_results = self.results.list_by_task(base.id)
        cand_results = self.results.list_by_task(candidate.id)
        return compare_tasks(base_results, cand_results)

    # ---------------- 后台执行 ----------------

    @classmethod
    def run_task(cls, task_id: uuid.UUID) -> None:
        """Celery 入口：加锁后跑两阶段。幂等（仅 pending 可执行）。"""
        lock = get_redis().lock(
            f"eval:run:{task_id}", timeout=settings.eval_run_lock_ttl_seconds
        )
        if not lock.acquire(blocking=False):
            return
        session = SessionLocal()
        try:
            task = session.get(EvalTask, task_id)
            if task is None or task.status != EvalTaskStatus.PENDING.value:
                return
            attempt = int((task.stats or {}).get("attempt", 0)) + 1
            task.stats = {**(task.stats or {}), "attempt": attempt}
            EVAL_TASK.ensure(task.status, EvalTaskStatus.RUNNING.value)
            task.status = EvalTaskStatus.RUNNING.value
            task.error_message = None
            session.commit()

            config = EvalRunConfig.from_snapshot(task.config_snapshot)
            try:
                executor = EvalExecutorService(session)
                executor.ensure_results(task)
                session.commit()
                session.expire_all()
                stage1 = executor.execute_stage1(task, config)
                session.expire_all()

                metrics = EvalMetricsService(session)
                stage2 = metrics.execute_stage2(task, config)
                session.expire_all()

                session.refresh(task)
                # attempt / 取消守卫：旧 worker 或被取消的任务不得覆盖最终状态
                if (task.stats or {}).get("attempt") != attempt or (
                    task.status != EvalTaskStatus.RUNNING.value
                ):
                    session.rollback()
                    return

                results = cls._reload_results(session, task.id)
                EvalReviewService(session).assign_queue(results, config)
                session.commit()
                session.expire_all()

                results = cls._reload_results(session, task.id)
                stats = aggregate_results(results, threshold=config.review_threshold)
                stats["stage1"] = stage1
                stats["stage2"] = stage2
                task = session.get(EvalTask, task_id)
                task.stats = {**(task.stats or {}), "result": stats}
                EVAL_TASK.ensure(task.status, EvalTaskStatus.SUCCEEDED.value)
                task.status = EvalTaskStatus.SUCCEEDED.value
                session.commit()
            except Exception as exc:  # noqa: BLE001 - 记录失败状态后交由上层
                session.rollback()
                task = session.get(EvalTask, task_id)
                if task is not None and task.status == EvalTaskStatus.RUNNING.value:
                    EVAL_TASK.ensure(task.status, EvalTaskStatus.FAILED.value)
                    task.status = EvalTaskStatus.FAILED.value
                    task.error_message = str(exc)[:1000]
                    session.commit()
                raise
        finally:
            session.close()
            try:
                lock.release()
            except Exception:  # noqa: BLE001 - 锁可能已过期
                pass

    @staticmethod
    def _reload_results(session: Session, task_id: uuid.UUID) -> list[Any]:
        return EvalResultRepository(session).list_by_task(task_id)

    def _task_or_404(self, principal: Principal, task_id: uuid.UUID) -> EvalTask:
        task = self.tasks.get(task_id)
        if task is None or task.workspace_id != principal.user.workspace_id:
            raise NotFoundError("评测任务不存在")
        return task


def _build_snapshot(payload: EvalTaskCreateRequest) -> dict[str, Any]:
    return {
        "top_k": payload.top_k,
        "doc_type": payload.doc_type,
        "generation_model": payload.generation_model,
        "eval_model": payload.eval_model,
        "prompt_version": ASK_SYSTEM_PROMPT_VERSION,
        # 评测固定跳过 FAQ，避免缓存绕过检索使 context 指标失真
        "faq_enabled": False,
        "metrics": payload.metrics or list(_DEFAULT_METRICS),
        "review_threshold": payload.review_threshold
        if payload.review_threshold is not None
        else settings.eval_review_faithfulness_threshold,
        "gen_concurrency": payload.gen_concurrency or settings.eval_gen_concurrency,
        "judge_concurrency": payload.judge_concurrency or settings.eval_judge_concurrency,
    }


def _enqueue(task_id: str) -> None:
    from app.workers.eval_tasks import run_eval_task

    run_eval_task.delay(task_id)
