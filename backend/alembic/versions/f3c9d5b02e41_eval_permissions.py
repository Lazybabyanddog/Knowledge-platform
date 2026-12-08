"""评测权限目录与内置角色授权

Revision ID: f3c9d5b02e41
Revises: e2b8c4a91f30
Create Date: 2026-12-07 10:30:00.000000

数据迁移（expand-only）：新增 eval:manage / eval:review 两条权限，
并授予内置角色——admin 两者、contributor 管理、reviewer 复核。
运行时权限以 role_permission 表为准，seed 不会给已初始化的角色追加授权，
故新权限必须在此显式授予，否则上线后无人可用。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f3c9d5b02e41"
down_revision: str | Sequence[str] | None = "e2b8c4a91f30"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (code, name, group_name, sort_order)
_PERMISSIONS: list[tuple[str, str, str, int]] = [
    ("eval:manage", "评测管理", "评测", 160),
    ("eval:review", "人工复核", "评测", 170),
]

# (role_code, permission_code)
_GRANTS: list[tuple[str, str]] = [
    ("admin", "eval:manage"),
    ("admin", "eval:review"),
    ("contributor", "eval:manage"),
    ("reviewer", "eval:review"),
]


def upgrade() -> None:
    connection = op.get_bind()
    for code, name, group_name, sort_order in _PERMISSIONS:
        connection.execute(
            sa.text(
                "INSERT INTO permission (code, name, group_name, sort_order) "
                "VALUES (:code, :name, :group_name, :sort_order) ON CONFLICT DO NOTHING"
            ),
            {"code": code, "name": name, "group_name": group_name, "sort_order": sort_order},
        )
    for role_code, permission_code in _GRANTS:
        connection.execute(
            sa.text(
                "INSERT INTO role_permission (role_id, permission_code) "
                "SELECT id, :permission_code FROM role WHERE code = :role_code "
                "ON CONFLICT DO NOTHING"
            ),
            {"role_code": role_code, "permission_code": permission_code},
        )


def downgrade() -> None:
    connection = op.get_bind()
    for _, permission_code in _GRANTS:
        connection.execute(
            sa.text(
                "DELETE FROM role_permission WHERE permission_code = :code"
            ),
            {"code": permission_code},
        )
    for code, *_ in _PERMISSIONS:
        connection.execute(
            sa.text("DELETE FROM permission WHERE code = :code"), {"code": code}
        )
