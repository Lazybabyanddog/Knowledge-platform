"""评测 Celery 任务入口（薄包装，逻辑在 EvalTaskService）。"""

from __future__ import annotations

import uuid

from app.workers.celery_app import celery_app


@celery_app.task(name="app.workers.eval_tasks.run_eval_task")
def run_eval_task(task_id: str) -> None:
    from app.services.eval_task_service import EvalTaskService

    EvalTaskService.run_task(uuid.UUID(task_id))
