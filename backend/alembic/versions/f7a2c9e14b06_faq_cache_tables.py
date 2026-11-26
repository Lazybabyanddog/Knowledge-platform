"""FAQ candidates, published entries, aliases and hit logs

Revision ID: f7a2c9e14b06
Revises: c8e1a4f92b73
Create Date: 2026-11-26 02:00:00.000000

纯 expand 迁移：新增 FAQ 候选、条目、别名、命中日志与来源关联表。
不新增权限（复用 qa:manage），不修改既有表。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "f7a2c9e14b06"
down_revision: str | Sequence[str] | None = "c8e1a4f92b73"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "faq_entry",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sensitivity", sa.String(length=16), nullable=False, server_default="public"),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "sources", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="[]"
        ),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="offline"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("stale_reason", sa.String(length=64), nullable=True),
        sa.Column("published_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["published_by"], ["app_user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_faq_entry_queue", "faq_entry", ["workspace_id", "status", "updated_at"]
    )
    op.create_index(
        "ix_faq_entry_workspace_sensitivity",
        "faq_entry",
        ["workspace_id", "sensitivity", "status"],
    )

    op.create_table(
        "faq_alias",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("faq_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sensitivity", sa.String(length=16), nullable=False, server_default="public"),
        sa.Column("normalized_question", sa.Text(), nullable=False),
        sa.Column("question_hash", sa.String(length=64), nullable=False),
        sa.Column("question_vec", Vector(1024), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(["faq_id"], ["faq_entry.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workspace_id", "sensitivity", "question_hash", name="uq_faq_alias_lookup"
        ),
    )
    op.create_index("ix_faq_alias_faq", "faq_alias", ["faq_id"])
    op.create_index(
        "ix_faq_alias_question_vec",
        "faq_alias",
        ["question_vec"],
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"question_vec": "vector_cosine_ops"},
    )

    op.create_table(
        "faq_candidate",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sensitivity", sa.String(length=16), nullable=False, server_default="public"),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("representative_question", sa.Text(), nullable=False),
        sa.Column("representative_hash", sa.String(length=64), nullable=False),
        sa.Column("question_vec", Vector(1024), nullable=True),
        sa.Column("answer", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "sources", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="[]"
        ),
        sa.Column("hit_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("dislike_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
        sa.Column("published_faq_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["published_faq_id"], ["faq_entry.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workspace_id",
            "sensitivity",
            "window_start",
            "representative_hash",
            name="uq_faq_candidate_window",
        ),
    )
    op.create_index(
        "ix_faq_candidate_queue", "faq_candidate", ["workspace_id", "status", "last_seen_at"]
    )
    op.create_index(
        "ix_faq_candidate_question_vec",
        "faq_candidate",
        ["question_vec"],
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"question_vec": "vector_cosine_ops"},
    )

    op.create_table(
        "faq_hit_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("faq_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("match_type", sa.String(length=16), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(["faq_id"], ["faq_entry.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["app_user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_faq_hit_log_faq", "faq_hit_log", ["faq_id", "created_at"])
    op.create_index("ix_faq_hit_log_workspace", "faq_hit_log", ["workspace_id", "created_at"])

    op.create_table(
        "faq_source_document",
        sa.Column("faq_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(["faq_id"], ["faq_entry.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["document.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("faq_id", "document_id"),
    )
    op.create_index("ix_faq_source_document_document", "faq_source_document", ["document_id"])


def downgrade() -> None:
    """Expand-only：回滚通过关闭 faq_enabled 完成，表结构保留。"""
    return None
