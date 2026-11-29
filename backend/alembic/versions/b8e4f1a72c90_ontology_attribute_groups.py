"""Ontology attribute groups and class references

Revision ID: b8e4f1a72c90
Revises: f7a2c9e14b06
Create Date: 2026-11-29 12:00:00.000000

纯 expand 迁移：新增公共属性组与类-组关联表，不回溯修改现有实体类属性。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b8e4f1a72c90"
down_revision: str | Sequence[str] | None = "f7a2c9e14b06"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ontology_attribute_group",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "attributes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["app_user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workspace_id", "code", name="uq_ontology_attribute_group_code"
        ),
        sa.CheckConstraint("status IN (0, 1)", name="ck_ontology_attribute_group_status"),
    )
    op.create_index(
        "ix_ontology_attribute_group_workspace",
        "ontology_attribute_group",
        ["workspace_id", "status"],
    )

    op.create_table(
        "ontology_class_attribute_group",
        sa.Column("class_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("group_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(["class_id"], ["ontology_class.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["group_id"], ["ontology_attribute_group.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("class_id", "group_id"),
    )
    op.create_index(
        "ix_ontology_class_attribute_group_group",
        "ontology_class_attribute_group",
        ["group_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ontology_class_attribute_group_group",
        table_name="ontology_class_attribute_group",
    )
    op.drop_table("ontology_class_attribute_group")
    op.drop_index(
        "ix_ontology_attribute_group_workspace",
        table_name="ontology_attribute_group",
    )
    op.drop_table("ontology_attribute_group")
