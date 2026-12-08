"""离线 RAG 评测：数据集、样本、任务、逐条结果与人工复核。

建模要点：
- 不引入全局「RAG 版本」实体，被测配置以 ``eval_task.config_snapshot`` 快照固化。
- ``eval_result`` 冗余 question/reference 等样本字段，使结果自洽、不受后续数据集编辑影响。
- ``eval_review`` 独立成表并只追加：人工复核是多人多轮可改判的过程，``eval_result``
  保持「自动评测单一事实」，人工叠加是过程数据。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infra.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class EvalDataset(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """评测数据集；version 随样本编辑递增，历史任务按其创建时版本归因。"""

    __tablename__ = "eval_dataset"
    __table_args__ = (Index("ix_eval_dataset_workspace", "workspace_id", "created_at"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    sample_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )


class EvalSample(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """评测样本；无答案问题 reference 可为空，正确行为由评估口径判定为拒答。"""

    __tablename__ = "eval_sample"
    __table_args__ = (Index("ix_eval_sample_dataset", "dataset_id", "status"),)

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("eval_dataset.id", ondelete="CASCADE"), nullable=False
    )
    # 冗余 workspace_id：按空间过滤与统计时无需回表 join 数据集
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    question: Mapped[str] = mapped_column(Text, nullable=False)
    question_type: Mapped[str] = mapped_column(String(16), nullable=False)
    reference: Mapped[str | None] = mapped_column(Text)
    # 标准答案是否完整：reference 不全时，context_recall/answer_correctness 不计入统计
    reference_complete: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    risk_level: Mapped[str] = mapped_column(
        String(8), nullable=False, default="medium", server_default="medium"
    )
    # 可选样本级检索范围：{"doc_type": "...", "document_ids": [...]}，空表示不限
    doc_scope: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="manual", server_default="manual"
    )
    # 来源溯源：如 {"qa_record_id": "..."}
    source_ref: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )


class EvalTask(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """评测任务；执行沿用 parse_task 的状态机 + 锁 + attempt 模式。"""

    __tablename__ = "eval_task"
    __table_args__ = (
        Index("ix_eval_task_workspace", "workspace_id", "status", "created_at"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    dataset_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("eval_dataset.id", ondelete="SET NULL")
    )
    # 任务创建时引用的数据集版本快照
    dataset_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    name: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    # 被测配置快照：top_k / faq_enabled / generation_model / prompt_version / eval_model / 阈值
    config_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    # 任务级统计快照：samples_total / executed / evaluated / failed / 聚合平均分
    stats: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    error_message: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )


class EvalResult(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """单条样本的评测结果：执行轨迹（阶段 1）+ 指标分数（阶段 2）。"""

    __tablename__ = "eval_result"
    __table_args__ = (
        # 同一任务内每条样本仅一条结果
        UniqueConstraint("task_id", "sample_id", name="uq_eval_result_task_sample"),
        Index("ix_eval_result_task_status", "task_id", "status"),
        Index("ix_eval_result_workspace_review", "workspace_id", "review_status", "review_priority"),
    )

    task_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("eval_task.id", ondelete="CASCADE"), nullable=False
    )
    # 样本可能被下架或删除，结果仍需保留以供追溯
    sample_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("eval_sample.id", ondelete="SET NULL")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    # 样本字段冗余快照，保证结果不受数据集后续编辑影响
    question: Mapped[str] = mapped_column(Text, nullable=False)
    question_type: Mapped[str] = mapped_column(String(16), nullable=False)
    reference: Mapped[str | None] = mapped_column(Text)
    reference_complete: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    risk_level: Mapped[str] = mapped_column(
        String(8), nullable=False, default="medium", server_default="medium"
    )
    # offline | online（二期线上抽样预留）
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="offline", server_default="offline"
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    # ---- 阶段 1：执行轨迹 ----
    retrieved_contexts: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    response: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    elapsed_ms: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    failure_reason: Mapped[str | None] = mapped_column(Text)
    # ---- 阶段 2：指标分数与理由 ----
    scores: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    reasons: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    # 评估器版本（模型 + ragas 版本），保证分数可复现
    eval_model: Mapped[str | None] = mapped_column(String(128))
    evaluator_version: Mapped[str | None] = mapped_column(String(64))
    # ---- 人工复核调度：入队状态与优先级 ----
    review_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    review_priority: Mapped[str] = mapped_column(
        String(8), nullable=False, default="low", server_default="low"
    )


class EvalReview(UUIDPrimaryKeyMixin, Base):
    """人工复核记录，只追加；多轮复核（有争议）每次生成一条新记录。"""

    __tablename__ = "eval_review"
    __table_args__ = (Index("ix_eval_review_result", "result_id", "created_at"),)

    result_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("eval_result.id", ondelete="CASCADE"), nullable=False
    )
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    reviewer_name: Mapped[str | None] = mapped_column(String(128))
    # 四维评分：{"correctness":0-2,"completeness":0-2,"relevance":0-2,"usability":0-2}
    human_scores: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    total_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # 关键业务事实一票否决：优先于四维总分
    veto: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    # 九类错误归因，如 ["retrieval_miss","hallucination"]
    error_types: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    # 本轮复核结论：passed | failed | disputed
    verdict: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
