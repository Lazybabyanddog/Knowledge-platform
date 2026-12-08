"""评测模块请求/响应模型（数据集与样本部分）。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.domain.enums import EvalQuestionType, EvalRiskLevel


class EvalDatasetItem(BaseModel):
    id: str
    name: str
    description: str | None = None
    version: int
    sample_count: int
    created_at: datetime


class EvalDatasetCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)


class EvalDatasetUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)


class EvalDatasetListResponse(BaseModel):
    items: list[EvalDatasetItem]
    total: int
    page: int
    page_size: int


class EvalSampleItem(BaseModel):
    id: str
    dataset_id: str
    question: str
    question_type: str
    reference: str | None = None
    reference_complete: bool
    risk_level: str
    doc_scope: dict[str, Any] = Field(default_factory=dict)
    source: str
    status: str
    created_at: datetime


class EvalSampleCreateRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    question_type: EvalQuestionType
    reference: str | None = Field(default=None, max_length=4000)
    reference_complete: bool = True
    risk_level: EvalRiskLevel = EvalRiskLevel.MEDIUM
    doc_scope: dict[str, Any] = Field(default_factory=dict)


class EvalSampleUpdateRequest(BaseModel):
    question: str | None = Field(default=None, min_length=1, max_length=2000)
    question_type: EvalQuestionType | None = None
    reference: str | None = Field(default=None, max_length=4000)
    reference_complete: bool | None = None
    risk_level: EvalRiskLevel | None = None
    doc_scope: dict[str, Any] | None = None
    status: str | None = Field(default=None, pattern="^(active|disabled)$")


class EvalSampleListResponse(BaseModel):
    items: list[EvalSampleItem]
    total: int
    page: int
    page_size: int


class EvalImportRequest(BaseModel):
    """批量导入：rows 为逐条样本字典，逐条校验、非法行单独返回。"""

    rows: list[dict[str, Any]] = Field(min_length=1)


class EvalImportErrorItem(BaseModel):
    row_index: int
    message: str


class EvalImportResponse(BaseModel):
    created: int
    errors: list[EvalImportErrorItem] = Field(default_factory=list)


class EvalBackfillRequest(BaseModel):
    """从问答记录回灌：取记录里的问题，补充标准答案后入库。"""

    qa_record_id: uuid.UUID
    question_type: EvalQuestionType
    reference: str = Field(min_length=1, max_length=4000)
    risk_level: EvalRiskLevel = EvalRiskLevel.MEDIUM


# ---------------- 评测任务 ----------------


class EvalTaskCreateRequest(BaseModel):
    dataset_id: uuid.UUID
    name: str | None = Field(default=None, max_length=128)
    top_k: int | None = Field(default=None, ge=1, le=50)
    doc_type: str | None = Field(default=None, max_length=32)
    generation_model: str | None = Field(default=None, max_length=128)
    eval_model: str | None = Field(default=None, max_length=128)
    metrics: list[str] | None = None
    review_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    gen_concurrency: int | None = Field(default=None, ge=1, le=16)
    judge_concurrency: int | None = Field(default=None, ge=1, le=16)


class EvalTaskItem(BaseModel):
    id: str
    dataset_id: str | None = None
    dataset_version: int
    name: str | None = None
    status: str
    config_snapshot: dict[str, Any] = Field(default_factory=dict)
    stats: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    created_at: datetime


class EvalTaskListResponse(BaseModel):
    items: list[EvalTaskItem]
    total: int
    page: int
    page_size: int


class EvalResultItem(BaseModel):
    id: str
    task_id: str
    question: str
    question_type: str
    reference: str | None = None
    response: str
    hit_count: int
    elapsed_ms: int
    scores: dict[str, Any] = Field(default_factory=dict)
    reasons: dict[str, Any] = Field(default_factory=dict)
    status: str
    review_status: str
    review_priority: str
    risk_level: str
    failure_reason: str | None = None


class EvalResultListResponse(BaseModel):
    items: list[EvalResultItem]
    total: int
    page: int
    page_size: int


# ---------------- 人工复核 ----------------


class EvalReviewSubmitRequest(BaseModel):
    """四维评分 0-2 分；关键业务事实错误触发一票否决，优先于总分。"""

    human_scores: dict[str, int] = Field(default_factory=dict)
    veto: bool = False
    error_types: list[str] = Field(default_factory=list)
    reason: str | None = Field(default=None, max_length=2000)
    promote_to_dataset: bool = False
    target_dataset_id: uuid.UUID | None = None


class EvalReviewItem(BaseModel):
    id: str
    result_id: str
    reviewer_name: str | None = None
    human_scores: dict[str, Any] = Field(default_factory=dict)
    total_score: int
    veto: bool
    error_types: list[str] = Field(default_factory=list)
    verdict: str
    reason: str | None = None
    created_at: datetime


class EvalQueueResponse(BaseModel):
    items: list[EvalResultItem]
    total: int


class EvalCompareRequest(BaseModel):
    base_task_id: uuid.UUID
    candidate_task_id: uuid.UUID


class EvalCompareResponse(BaseModel):
    metric_diffs: dict[str, dict[str, float | None]]
    improved: list[dict[str, Any]] = Field(default_factory=list)
    regressed: list[dict[str, Any]] = Field(default_factory=list)
