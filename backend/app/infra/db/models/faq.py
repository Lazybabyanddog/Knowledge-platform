"""FAQ 候选、已发布条目、别名、命中日志与来源关联。

FAQ 的权威数据在 PostgreSQL；Redis 只作为可丢失缓存。别名表支持一条 FAQ
对应多个问法，精确匹配走 question_hash 唯一约束，语义匹配走向量近邻。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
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

EMBEDDING_DIM = 1024


class FaqEntry(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """经人工确认发布的 FAQ 条目。"""

    __tablename__ = "faq_entry"
    __table_args__ = (
        Index("ix_faq_entry_queue", "workspace_id", "status", "updated_at"),
        Index(
            "ix_faq_entry_workspace_sensitivity",
            "workspace_id",
            "sensitivity",
            "status",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    sensitivity: Mapped[str] = mapped_column(
        String(16), nullable=False, default="public", server_default="public"
    )
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    sources: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="offline", server_default="offline"
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    stale_reason: Mapped[str | None] = mapped_column(String(64))
    published_by: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FaqAlias(UUIDPrimaryKeyMixin, Base):
    """FAQ 的一个可命中问法。"""

    __tablename__ = "faq_alias"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "sensitivity", "question_hash", name="uq_faq_alias_lookup"
        ),
        Index("ix_faq_alias_faq", "faq_id"),
        Index(
            "ix_faq_alias_question_vec",
            "question_vec",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"question_vec": "vector_cosine_ops"},
        ),
    )

    faq_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("faq_entry.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    sensitivity: Mapped[str] = mapped_column(
        String(16), nullable=False, default="public", server_default="public"
    )
    normalized_question: Mapped[str] = mapped_column(Text, nullable=False)
    question_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    question_vec: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class FaqCandidate(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """高频问答聚类形成的候选；发布前不参与命中。"""

    __tablename__ = "faq_candidate"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "sensitivity",
            "window_start",
            "representative_hash",
            name="uq_faq_candidate_window",
        ),
        Index("ix_faq_candidate_queue", "workspace_id", "status", "last_seen_at"),
        Index(
            "ix_faq_candidate_question_vec",
            "question_vec",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"question_vec": "vector_cosine_ops"},
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    sensitivity: Mapped[str] = mapped_column(
        String(16), nullable=False, default="public", server_default="public"
    )
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    representative_question: Mapped[str] = mapped_column(Text, nullable=False)
    representative_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    question_vec: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    answer: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    sources: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    dislike_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )
    published_faq_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("faq_entry.id", ondelete="SET NULL")
    )
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class FaqHitLog(UUIDPrimaryKeyMixin, Base):
    """FAQ 命中日志；不参与高频候选统计。"""

    __tablename__ = "faq_hit_log"
    __table_args__ = (
        Index("ix_faq_hit_log_faq", "faq_id", "created_at"),
        Index("ix_faq_hit_log_workspace", "workspace_id", "created_at"),
    )

    faq_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("faq_entry.id", ondelete="RESTRICT"), nullable=False
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    match_type: Mapped[str] = mapped_column(String(16), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class FaqSourceDocument(Base):
    """FAQ 与来源文档的关联；文档改版时据此反查并标记过期。"""

    __tablename__ = "faq_source_document"
    __table_args__ = (Index("ix_faq_source_document_document", "document_id"),)

    faq_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("faq_entry.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("document.id", ondelete="CASCADE"), primary_key=True
    )
