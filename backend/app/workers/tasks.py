"""解析与抽取任务入口：worker 内独立开会话，执行完立即释放。"""

from __future__ import annotations

import logging
import uuid

from app.core.config import settings
from app.infra.db.session import SessionLocal
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="parse.document", bind=True, max_retries=0)
def run_parse_task(self, task_id: str) -> None:  # noqa: ANN001 - Celery 注入 self
    from app.services.parse_task_service import ParseTaskService

    db = SessionLocal()
    try:
        ParseTaskService(db).execute(uuid.UUID(task_id))
    finally:
        db.close()


@celery_app.task(name="extract.knowledge", bind=True, max_retries=0)
def run_extraction_task(self, task_id: str) -> None:  # noqa: ANN001 - Celery 注入 self
    from app.services.extraction_service import ExtractionService

    db = SessionLocal()
    try:
        ExtractionService(db).execute(uuid.UUID(task_id))
    finally:
        db.close()


@celery_app.task(name="index.document_version", bind=True, max_retries=0)
def run_index_version(self, version_id: str) -> None:  # noqa: ANN001 - Celery 注入 self
    """为一个文档版本重建索引；失败时把原因写回版本，便于页面展示与重试。"""
    from app.services.index_service import IndexBuildError, build_version_index, mark_index_failed

    db = SessionLocal()
    try:
        build_version_index(db, uuid.UUID(version_id))
        db.commit()
    except IndexBuildError as exc:
        db.rollback()
        mark_index_failed(db, uuid.UUID(version_id), str(exc))
        raise
    except Exception as exc:  # noqa: BLE001 - 任何异常都要留下可诊断状态
        db.rollback()
        mark_index_failed(db, uuid.UUID(version_id), f"索引任务异常: {exc}")
        raise
    finally:
        db.close()


@celery_app.task(name="watchdog.sweep", bind=True, max_retries=0)
def sweep_stale_tasks(self) -> None:  # noqa: ANN001 - Celery 注入 self
    """看护定时入口：只做状态收尾与重投，不承担任何业务处理。"""
    from app.services.task_watchdog import sweep_stale_tasks as sweep

    db = SessionLocal()
    try:
        result = sweep(db)
        if result["parse"] or result["extraction"]:
            logger.warning("看护重排 parse=%s extraction=%s", result["parse"], result["extraction"])
    finally:
        db.close()


@celery_app.task(name="index.purge", bind=True, max_retries=0)
def run_index_purge(self, version_id: str) -> None:  # noqa: ANN001 - Celery 注入 self
    """清理版本索引：下架、删除、重新解析时调用。"""
    from app.infra.db.models.document import DocumentVersion
    from app.services.index_service import purge_version_chunks

    db = SessionLocal()
    try:
        version = db.get(DocumentVersion, uuid.UUID(version_id))
        if version is not None:
            purge_version_chunks(db, version)
        db.commit()
    finally:
        db.close()


@celery_app.task(name="faq.generate_candidates", bind=True, max_retries=0)
def generate_faq_candidates(self) -> int:  # noqa: ANN001 - Celery 注入 self
    """定时生成 FAQ 候选；总开关关闭时直接跳过。"""
    if not settings.faq_enabled:
        return 0

    from app.services.faq_candidate_service import FaqCandidateService

    db = SessionLocal()
    try:
        return FaqCandidateService(db).generate()
    finally:
        db.close()
