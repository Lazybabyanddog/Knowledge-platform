"""公共属性组合并规则。"""

from __future__ import annotations

import pytest

from app.core.exceptions import ConflictError
from app.services.ontology_service import merge_attributes

NAME = {"code": "name", "name": "姓名", "type": "string", "description": "姓名"}
EMAIL = {
    "code": "company_email",
    "name": "公司邮箱",
    "type": "string",
    "description": "公司邮箱",
}
ROLE = {
    "code": "project_role",
    "name": "项目角色",
    "type": "string",
    "description": "项目角色",
}


def test_merge_without_groups_keeps_local_attributes() -> None:
    merged = merge_attributes({"name": NAME})

    assert set(merged) == {"name"}
    assert merged["name"]["description"] == "姓名"


def test_merge_group_and_local_attributes() -> None:
    merged = merge_attributes(
        {"project_role": ROLE},
        [("person_base", {"name": NAME, "company_email": EMAIL})],
    )

    assert set(merged) == {"name", "company_email", "project_role"}


def test_strict_merge_rejects_group_group_conflict() -> None:
    with pytest.raises(ConflictError) as exc:
        merge_attributes(
            {},
            [
                ("group_a", {"name": NAME}),
                ("group_b", {"name": NAME}),
            ],
        )

    assert exc.value.data["reason"] == "group_conflict"
    assert exc.value.data["attribute"] == "name"


def test_strict_merge_rejects_group_local_conflict() -> None:
    with pytest.raises(ConflictError) as exc:
        merge_attributes({"name": NAME}, [("person_base", {"name": NAME})])

    assert exc.value.data["reason"] == "class_conflict"
    assert exc.value.data["attribute"] == "name"


def test_lenient_merge_prefers_local_attribute() -> None:
    local = {**NAME, "description": "本地姓名"}
    merged = merge_attributes(
        {"name": local},
        [("person_base", {"name": NAME})],
        strict=False,
        class_code="dept_a_employee",
    )

    assert merged["name"]["description"] == "本地姓名"
