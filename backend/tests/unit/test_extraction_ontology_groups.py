"""抽取 payload 必须使用公共属性组与本地属性的并集。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from app.domain.knowledge import KIND_IDENTITY, compute_identity
from app.infra.llm.prompts import ontology_prompt
from app.pipelines.extract.validators import coerce_attributes
from app.services.extraction_service import ontology_payload

NAME = {"code": "name", "name": "姓名", "type": "string", "description": "姓名"}
EMPLOYEE_NO = {
    "code": "employee_no",
    "name": "工号",
    "type": "string",
    "description": "工号",
    "required": True,
}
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


def _class_row() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        code="dept_a_employee",
        name="A 部门员工",
        description="A 部门人员",
        attributes={"project_role": ROLE},
        identity_keys=["employee_no"],
    )


def _group_row() -> SimpleNamespace:
    return SimpleNamespace(
        code="person_base",
        attributes={"name": NAME, "employee_no": EMPLOYEE_NO, "company_email": EMAIL},
    )


def test_payload_merges_group_attributes_and_supports_identity_keys() -> None:
    row = _class_row()
    classes, relations = ontology_payload(
        {row.code: row}, {}, {row.id: [_group_row()]}
    )

    assert set(classes[row.code]["attributes"]) == {
        "name",
        "employee_no",
        "company_email",
        "project_role",
    }
    assert classes[row.code]["identity_keys"] == ["employee_no"]

    cleaned, problems = coerce_attributes(
        {"employee_no": "E001", "name": "张三", "project_role": "负责人"},
        classes[row.code]["attributes"],
    )
    assert cleaned == {
        "employee_no": "E001",
        "name": "张三",
        "project_role": "负责人",
    }
    assert problems == []

    kind, value = compute_identity(
        classes[row.code], {"employee_no": "E001"}, "张三", ["工号 E001，姓名张三"]
    )
    assert kind == KIND_IDENTITY
    assert value == "E001"


def test_prompt_includes_shared_and_local_attributes() -> None:
    row = _class_row()
    classes, relations = ontology_payload(
        {row.code: row}, {}, {row.id: [_group_row()]}
    )
    prompt = ontology_prompt([classes[row.code]], list(relations.values()))

    assert "employee_no" in prompt
    assert "company_email" in prompt
    assert "project_role" in prompt


def test_payload_without_groups_keeps_previous_behavior() -> None:
    row = _class_row()
    classes, relations = ontology_payload({row.code: row}, {})

    assert set(classes[row.code]["attributes"]) == {"project_role"}
    assert classes[row.code]["attributes"]["project_role"]["description"] == "项目角色"
    assert relations == {}
