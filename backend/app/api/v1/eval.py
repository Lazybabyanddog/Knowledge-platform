"""评测模块接口：数据集与样本管理。

管理类接口需要 ``eval:manage``；人工复核接口在后续路由中需要 ``eval:review``。
"""

from __future__ import annotations

import csv
import io
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from sqlalchemy.orm import Session

from app.core.deps import Principal, client_ip, require_permission
from app.core.exceptions import BadRequestError
from app.domain.policies import Permission
from app.infra.db.session import get_db
from app.infra.db.repositories import EvalResultRepository
from app.schemas.eval import (
    EvalBackfillRequest,
    EvalCompareRequest,
    EvalCompareResponse,
    EvalDatasetCreateRequest,
    EvalDatasetItem,
    EvalDatasetListResponse,
    EvalDatasetUpdateRequest,
    EvalImportRequest,
    EvalImportResponse,
    EvalQueueResponse,
    EvalResultItem,
    EvalResultListResponse,
    EvalReviewItem,
    EvalReviewSubmitRequest,
    EvalSampleCreateRequest,
    EvalSampleItem,
    EvalSampleListResponse,
    EvalSampleUpdateRequest,
    EvalTaskCreateRequest,
    EvalTaskItem,
    EvalTaskListResponse,
)
from app.services.eval_dataset_service import EvalDatasetService
from app.services.eval_review_service import EvalReviewService
from app.services.eval_task_service import EvalTaskService

DbSession = Annotated[Session, Depends(get_db)]
EvalManager = Annotated[Principal, Depends(require_permission(Permission.EVAL_MANAGE))]
EvalReviewer = Annotated[Principal, Depends(require_permission(Permission.EVAL_REVIEW))]

datasets_router = APIRouter(prefix="/eval/datasets", tags=["评测数据集"])
tasks_router = APIRouter(prefix="/eval/tasks", tags=["评测任务"])
reviews_router = APIRouter(prefix="/eval/reviews", tags=["人工复核"])


def _rows_from_upload(filename: str, content: bytes) -> list[dict[str, Any]]:
    """把上传文件解析成行字典；CSV 用标准库，Excel 用 pandas（未装时明确报错）。"""
    name = (filename or "").lower()
    if name.endswith(".csv"):
        text = content.decode("utf-8-sig")
        return [dict(row) for row in csv.DictReader(io.StringIO(text))]
    if name.endswith((".xlsx", ".xls")):
        try:
            import pandas as pd  # 延迟导入：仅在 Excel 导入时才需要
        except ImportError as exc:  # pragma: no cover - 依赖缺失路径
            raise BadRequestError("未安装 Excel 解析依赖，请改用 CSV 导入") from exc
        frame = pd.read_excel(io.BytesIO(content))
        frame = frame.where(pd.notna(frame), None)
        return [dict(row) for row in frame.to_dict(orient="records")]
    raise BadRequestError("仅支持 .csv / .xlsx 文件导入")


@datasets_router.get("", response_model=EvalDatasetListResponse, summary="评测数据集列表")
def list_datasets(
    principal: EvalManager,
    db: DbSession,
    name: Annotated[str | None, Query(description="按名称模糊搜索")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> EvalDatasetListResponse:
    items, total = EvalDatasetService(db).list_datasets(
        principal, name=name, page=page, page_size=page_size
    )
    return EvalDatasetListResponse(items=items, total=total, page=page, page_size=page_size)


@datasets_router.post("", response_model=EvalDatasetItem, summary="创建评测数据集")
def create_dataset(
    payload: EvalDatasetCreateRequest,
    request: Request,
    principal: EvalManager,
    db: DbSession,
) -> EvalDatasetItem:
    return EvalDatasetService(db).create_dataset(principal, payload, ip=client_ip(request))


@datasets_router.get("/{dataset_id}", response_model=EvalDatasetItem, summary="评测数据集详情")
def get_dataset(dataset_id: uuid.UUID, principal: EvalManager, db: DbSession) -> EvalDatasetItem:
    return EvalDatasetService(db).get_dataset(principal, dataset_id)


@datasets_router.put("/{dataset_id}", response_model=EvalDatasetItem, summary="更新评测数据集")
def update_dataset(
    dataset_id: uuid.UUID,
    payload: EvalDatasetUpdateRequest,
    request: Request,
    principal: EvalManager,
    db: DbSession,
) -> EvalDatasetItem:
    return EvalDatasetService(db).update_dataset(
        principal, dataset_id, payload, ip=client_ip(request)
    )


@datasets_router.delete("/{dataset_id}", summary="删除评测数据集")
def delete_dataset(
    dataset_id: uuid.UUID, request: Request, principal: EvalManager, db: DbSession
) -> dict[str, bool]:
    EvalDatasetService(db).delete_dataset(principal, dataset_id, ip=client_ip(request))
    return {"deleted": True}


@datasets_router.get(
    "/{dataset_id}/samples", response_model=EvalSampleListResponse, summary="样本列表"
)
def list_samples(
    dataset_id: uuid.UUID,
    principal: EvalManager,
    db: DbSession,
    question_type: Annotated[str | None, Query(description="按问题类型过滤")] = None,
    status: Annotated[str | None, Query(description="active / disabled")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 20,
) -> EvalSampleListResponse:
    items, total = EvalDatasetService(db).list_samples(
        principal,
        dataset_id,
        question_type=question_type,
        status=status,
        page=page,
        page_size=page_size,
    )
    return EvalSampleListResponse(items=items, total=total, page=page, page_size=page_size)


@datasets_router.post(
    "/{dataset_id}/samples", response_model=EvalSampleItem, summary="新增样本"
)
def add_sample(
    dataset_id: uuid.UUID,
    payload: EvalSampleCreateRequest,
    request: Request,
    principal: EvalManager,
    db: DbSession,
) -> EvalSampleItem:
    return EvalDatasetService(db).add_sample(
        principal, dataset_id, payload, ip=client_ip(request)
    )


@datasets_router.put(
    "/{dataset_id}/samples/{sample_id}", response_model=EvalSampleItem, summary="更新样本"
)
def update_sample(
    dataset_id: uuid.UUID,
    sample_id: uuid.UUID,
    payload: EvalSampleUpdateRequest,
    request: Request,
    principal: EvalManager,
    db: DbSession,
) -> EvalSampleItem:
    return EvalDatasetService(db).update_sample(
        principal, dataset_id, sample_id, payload, ip=client_ip(request)
    )


@datasets_router.post(
    "/{dataset_id}/samples/import",
    response_model=EvalImportResponse,
    summary="批量导入样本（JSON 行）",
)
def import_samples(
    dataset_id: uuid.UUID,
    payload: EvalImportRequest,
    request: Request,
    principal: EvalManager,
    db: DbSession,
) -> EvalImportResponse:
    return EvalDatasetService(db).import_rows(
        principal, dataset_id, payload.rows, ip=client_ip(request)
    )


@datasets_router.post(
    "/{dataset_id}/samples/import-file",
    response_model=EvalImportResponse,
    summary="批量导入样本（CSV/Excel 文件）",
)
async def import_samples_file(
    dataset_id: uuid.UUID,
    request: Request,
    principal: EvalManager,
    db: DbSession,
    file: Annotated[UploadFile, File(description="CSV 或 XLSX")],
) -> EvalImportResponse:
    content = await file.read()
    rows = _rows_from_upload(file.filename or "", content)
    return EvalDatasetService(db).import_rows(
        principal, dataset_id, rows, ip=client_ip(request)
    )


@datasets_router.post(
    "/{dataset_id}/samples/backfill",
    response_model=EvalSampleItem,
    summary="从问答记录回灌样本",
)
def backfill_sample(
    dataset_id: uuid.UUID,
    payload: EvalBackfillRequest,
    request: Request,
    principal: EvalManager,
    db: DbSession,
) -> EvalSampleItem:
    return EvalDatasetService(db).backfill_from_qa(
        principal, dataset_id, payload, ip=client_ip(request)
    )


def _result_item(result) -> EvalResultItem:  # noqa: ANN001
    return EvalResultItem(
        id=str(result.id),
        task_id=str(result.task_id),
        question=result.question,
        question_type=result.question_type,
        reference=result.reference,
        response=result.response,
        hit_count=result.hit_count,
        elapsed_ms=result.elapsed_ms,
        scores=dict(result.scores or {}),
        reasons=dict(result.reasons or {}),
        status=result.status,
        review_status=result.review_status,
        review_priority=result.review_priority,
        risk_level=result.risk_level,
        failure_reason=result.failure_reason,
    )


def _review_item(review) -> EvalReviewItem:  # noqa: ANN001
    return EvalReviewItem(
        id=str(review.id),
        result_id=str(review.result_id),
        reviewer_name=review.reviewer_name,
        human_scores=dict(review.human_scores or {}),
        total_score=review.total_score,
        veto=review.veto,
        error_types=list(review.error_types or []),
        verdict=review.verdict,
        reason=review.reason,
        created_at=review.created_at,
    )


# ---------------- 评测任务 ----------------


@tasks_router.post("", response_model=EvalTaskItem, summary="创建评测任务")
def create_task(
    payload: EvalTaskCreateRequest,
    request: Request,
    principal: EvalManager,
    db: DbSession,
) -> EvalTaskItem:
    return EvalTaskService(db).create_task(principal, payload, ip=client_ip(request))


@tasks_router.get("", response_model=EvalTaskListResponse, summary="评测任务列表")
def list_tasks(
    principal: EvalManager,
    db: DbSession,
    status: Annotated[str | None, Query(description="任务状态")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> EvalTaskListResponse:
    items, total = EvalTaskService(db).list_tasks(
        principal, status=status, page=page, page_size=page_size
    )
    return EvalTaskListResponse(items=items, total=total, page=page, page_size=page_size)


@tasks_router.post("/compare", response_model=EvalCompareResponse, summary="两任务回归对比")
def compare_tasks(
    payload: EvalCompareRequest, principal: EvalManager, db: DbSession
) -> EvalCompareResponse:
    data = EvalTaskService(db).compare(
        principal, payload.base_task_id, payload.candidate_task_id
    )
    return EvalCompareResponse(**data)


@tasks_router.get("/{task_id}", response_model=EvalTaskItem, summary="评测任务详情")
def get_task(task_id: uuid.UUID, principal: EvalManager, db: DbSession) -> EvalTaskItem:
    return EvalTaskService(db).get_task(principal, task_id)


@tasks_router.post("/{task_id}/cancel", response_model=EvalTaskItem, summary="取消评测任务")
def cancel_task(
    task_id: uuid.UUID, request: Request, principal: EvalManager, db: DbSession
) -> EvalTaskItem:
    return EvalTaskService(db).cancel_task(principal, task_id, ip=client_ip(request))


@tasks_router.post(
    "/{task_id}/rerun-failed", response_model=EvalTaskItem, summary="仅重跑失败样本"
)
def rerun_failed(
    task_id: uuid.UUID, request: Request, principal: EvalManager, db: DbSession
) -> EvalTaskItem:
    return EvalTaskService(db).rerun_failed(principal, task_id, ip=client_ip(request))


@tasks_router.get(
    "/{task_id}/results", response_model=EvalResultListResponse, summary="任务逐条结果"
)
def list_task_results(
    task_id: uuid.UUID,
    principal: EvalManager,
    db: DbSession,
    status: Annotated[str | None, Query(description="单条执行状态")] = None,
) -> EvalResultListResponse:
    EvalTaskService(db).get_task(principal, task_id)  # 归属与权限校验
    rows = EvalResultRepository(db).list_by_task(task_id, status=status)
    items = [_result_item(row) for row in rows]
    return EvalResultListResponse(items=items, total=len(items), page=1, page_size=len(items) or 20)


# ---------------- 人工复核 ----------------


@reviews_router.get("/queue", response_model=EvalQueueResponse, summary="人工复核队列")
def review_queue(
    principal: EvalReviewer,
    db: DbSession,
    status: Annotated[str | None, Query(description="pending / in_review")] = None,
    priority: Annotated[str | None, Query(description="high / medium / low")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 20,
) -> EvalQueueResponse:
    rows, total = EvalReviewService(db).list_queue(
        principal, status=status, priority=priority, page=page, page_size=page_size
    )
    return EvalQueueResponse(items=[_result_item(row) for row in rows], total=total)


@reviews_router.get(
    "/results/{result_id}", summary="复核详情（结果 + 历史复核记录）"
)
def review_detail(result_id: uuid.UUID, principal: EvalReviewer, db: DbSession) -> dict:
    result, reviews = EvalReviewService(db).get_detail(principal, result_id)
    return {
        "result": _result_item(result),
        "reviews": [_review_item(review) for review in reviews],
    }


@reviews_router.post(
    "/results/{result_id}/submit", response_model=EvalReviewItem, summary="提交人工复核"
)
def submit_review(
    result_id: uuid.UUID,
    payload: EvalReviewSubmitRequest,
    request: Request,
    principal: EvalReviewer,
    db: DbSession,
) -> EvalReviewItem:
    review, _promoted = EvalReviewService(db).submit_review(
        principal, result_id, payload, ip=client_ip(request)
    )
    return _review_item(review)


__all__ = ["datasets_router", "reviews_router", "tasks_router"]
