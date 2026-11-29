"""本体管理集成测试（任务 5.1–5.3）。"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.infra.db.models import (
    AuditLog,
    OntologyAttributeGroup,
    OntologyClass,
    OntologyRelation,
)
from app.infra.db.session import SessionLocal
from app.infra.graph.driver import graph_session

CLASSES = "/api/v1/ontology/classes"
RELATIONS = "/api/v1/ontology/relations"
GROUPS = "/api/v1/ontology/attribute-groups"


@pytest.fixture
def ontology_cleanup(graph_db: None) -> Iterator[list[str]]:
    codes: list[str] = []
    yield codes

    session = SessionLocal()
    try:
        session.execute(delete(OntologyRelation).where(OntologyRelation.code.in_(codes)))
        session.execute(delete(OntologyClass).where(OntologyClass.code.in_(codes)))
        session.execute(
            delete(OntologyAttributeGroup).where(OntologyAttributeGroup.code.in_(codes))
        )
        session.commit()
    finally:
        session.close()
    with graph_session() as graph:
        graph.run(
            "MATCH (c:Class) WHERE c.code IN $codes DETACH DELETE c", codes=codes
        ).consume()


def _code(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _create_class(
    client: TestClient,
    headers: dict[str, str],
    cleanup: list[str],
    *,
    code: str,
    name: str = "测试实体类",
    parent_id: str | None = None,
    status: int = 0,
    attributes: dict[str, Any] | None = None,
    attribute_group_ids: list[str] | None = None,
    identity_keys: list[str] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "code": code,
        "name": name,
        "attributes": attributes if attributes is not None else {"owner": "string"},
        "status": status,
    }
    if parent_id:
        payload["parent_id"] = parent_id
    if attribute_group_ids is not None:
        payload["attribute_group_ids"] = attribute_group_ids
    if identity_keys is not None:
        payload["identity_keys"] = identity_keys
    resp = client.post(CLASSES, headers=headers, json=payload)
    assert resp.status_code == 201, resp.text
    cleanup.append(code)
    return resp.json()["data"]


def _create_group(
    client: TestClient,
    headers: dict[str, str],
    cleanup: list[str],
    *,
    code: str,
    attributes: dict[str, Any],
    name: str = "公共属性组",
    status: int = 0,
) -> dict[str, Any]:
    resp = client.post(
        GROUPS,
        headers=headers,
        json={
            "code": code,
            "name": name,
            "attributes": attributes,
            "status": status,
        },
    )
    assert resp.status_code == 201, resp.text
    cleanup.append(code)
    return resp.json()["data"]


def _create_relation(
    client: TestClient,
    headers: dict[str, str],
    cleanup: list[str],
    *,
    code: str,
    source_id: str,
    target_id: str,
    status: int = 0,
) -> dict[str, Any]:
    resp = client.post(
        RELATIONS,
        headers=headers,
        json={
            "code": code,
            "name": "测试关系",
            "source_class_id": source_id,
            "target_class_id": target_id,
            "status": status,
        },
    )
    assert resp.status_code == 201, resp.text
    cleanup.append(code)
    return resp.json()["data"]


def test_create_class_projects_to_neo4j(
    client: TestClient,
    db: Session,
    auth_headers: dict[str, str],
    ontology_cleanup: list[str],
) -> None:
    code = _code("person")
    request_id = f"ontology-create-{uuid.uuid4().hex[:8]}"
    resp = client.post(
        CLASSES,
        headers={**auth_headers, "X-Request-Id": request_id},
        json={"code": code, "name": "人员", "attributes": {"owner": "string"}, "status": 0},
    )
    assert resp.status_code == 201, resp.text
    created = resp.json()["data"]
    ontology_cleanup.append(code)

    assert created["code"] == code
    assert created["version"] >= 1
    assert created["status"] == 0

    audit = db.scalars(
        select(AuditLog).where(
            AuditLog.action == "ontology.class_create", AuditLog.request_id == request_id
        )
    ).one()
    assert audit.after["status"] == 0

    listed = client.get(CLASSES, headers=auth_headers).json()["data"]
    assert [item["code"] for item in listed["items"]].count(code) == 1
    assert listed["version"] == max(item["version"] for item in listed["items"])

    with graph_session() as graph:
        record = graph.run(
            "MATCH (c:Class {code: $code}) RETURN c", code=code
        ).single()
    assert record is not None
    assert record["c"]["name"] == "人员"
    assert record["c"]["status"] == 0


def test_class_code_unique_and_write_permissions(
    client: TestClient,
    auth_headers: dict[str, str],
    role_headers: Callable[[list[str]], dict[str, str]],
    ontology_cleanup: list[str],
) -> None:
    code = _code("org")
    _create_class(client, auth_headers, ontology_cleanup, code=code)

    duplicated = client.post(
        CLASSES, headers=auth_headers, json={"code": code, "name": "重复", "status": 0}
    )
    assert duplicated.status_code == 409
    assert duplicated.json()["data"]["code"] == code

    contributor = role_headers(["contributor"])
    assert (
        client.post(
            CLASSES,
            headers=contributor,
            json={"code": _code("x"), "name": "越权", "status": 0},
        )
    ).status_code == 403
    viewer = role_headers(["viewer"])
    assert client.get(CLASSES, headers=viewer).status_code == 200


def test_class_update_versions_and_rejects_cycle(
    client: TestClient,
    auth_headers: dict[str, str],
    ontology_cleanup: list[str],
) -> None:
    parent = _create_class(client, auth_headers, ontology_cleanup, code=_code("unit"), name="部门")
    child = _create_class(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("team"),
        name="小组",
        parent_id=parent["id"],
    )
    assert child["parent_id"] == parent["id"]

    cyclic = client.patch(
        f"{CLASSES}/{parent['id']}", headers=auth_headers, json={"parent_id": child["id"]}
    )
    assert cyclic.status_code == 400
    assert "父类" in cyclic.json()["message"]

    renamed = client.patch(
        f"{CLASSES}/{parent['id']}", headers=auth_headers, json={"name": "一级部门"}
    )
    assert renamed.status_code == 200
    updated = renamed.json()["data"]
    assert updated["name"] == "一级部门"
    assert updated["version"] > parent["version"]
    assert updated["parent_id"] is None

    invalid = client.patch(
        f"{CLASSES}/{child['id']}", headers=auth_headers, json={"status": 1}
    )
    assert invalid.status_code == 200
    assert invalid.json()["data"]["status"] == 1

    visible = client.get(CLASSES, headers=auth_headers).json()["data"]
    assert child["code"] not in {item["code"] for item in visible["items"]}
    disabled_list = client.get(
        CLASSES, headers=auth_headers, params={"include_disabled": True}
    ).json()["data"]
    disabled_items = {item["code"]: item for item in disabled_list["items"]}
    assert child["code"] in disabled_items
    assert disabled_items[child["code"]]["status"] == 1

    bad_status = client.patch(
        f"{CLASSES}/{parent['id']}", headers=auth_headers, json={"status": 2}
    )
    assert bad_status.status_code == 400

    legacy_status = client.patch(
        f"{CLASSES}/{parent['id']}", headers=auth_headers, json={"status": "active"}
    )
    assert legacy_status.status_code == 400


def test_relation_requires_existing_classes(
    client: TestClient,
    auth_headers: dict[str, str],
    ontology_cleanup: list[str],
) -> None:
    source = _create_class(client, auth_headers, ontology_cleanup, code=_code("person"))
    target = _create_class(client, auth_headers, ontology_cleanup, code=_code("system"))

    relation = _create_relation(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("owns"),
        source_id=source["id"],
        target_id=target["id"],
    )
    assert relation["source_class_code"] == source["code"]
    assert relation["target_class_code"] == target["code"]

    missing = client.post(
        RELATIONS,
        headers=auth_headers,
        json={
            "code": _code("bad"),
            "name": "悬空关系",
            "source_class_id": str(uuid.uuid4()),
            "target_class_id": target["id"],
            "status": 0,
        },
    )
    assert missing.status_code == 404

    duplicated = client.post(
        RELATIONS,
        headers=auth_headers,
        json={
            "code": relation["code"],
            "name": "重复关系",
            "source_class_id": source["id"],
            "target_class_id": target["id"],
            "status": 0,
        },
    )
    assert duplicated.status_code == 409

    listed = client.get(RELATIONS, headers=auth_headers).json()["data"]
    assert relation["code"] in {item["code"] for item in listed["items"]}


def test_relation_code_allows_mixed_case_and_stays_case_sensitive(
    client: TestClient,
    auth_headers: dict[str, str],
    ontology_cleanup: list[str],
) -> None:
    source = _create_class(client, auth_headers, ontology_cleanup, code=_code("person"))
    target = _create_class(client, auth_headers, ontology_cleanup, code=_code("case"))

    upper_code = f"HAS_PLAINTIFF_{uuid.uuid4().hex[:6].upper()}"
    lower_code = upper_code.lower()
    upper = _create_relation(
        client,
        auth_headers,
        ontology_cleanup,
        code=upper_code,
        source_id=source["id"],
        target_id=target["id"],
    )
    lower = _create_relation(
        client,
        auth_headers,
        ontology_cleanup,
        code=lower_code,
        source_id=source["id"],
        target_id=target["id"],
    )

    assert upper["code"] == upper_code
    assert lower["code"] == lower_code
    listed_codes = {
        item["code"] for item in client.get(RELATIONS, headers=auth_headers).json()["data"]["items"]
    }
    assert {upper_code, lower_code} <= listed_codes


def test_class_code_rejects_invalid_shapes(
    client: TestClient,
    auth_headers: dict[str, str],
) -> None:
    for bad_code in ("2party", "has-plaintiff", "_internal", "a"):
        resp = client.post(
            CLASSES,
            headers=auth_headers,
            json={"code": bad_code, "name": "非法编码", "status": 0},
        )
        assert resp.status_code == 400, bad_code
        fields = {item["field"] for item in resp.json()["data"]}
        assert "body.code" in fields, resp.text


def test_create_requires_status_within_zero_or_one(
    client: TestClient,
    auth_headers: dict[str, str],
) -> None:
    missing = client.post(
        CLASSES, headers=auth_headers, json={"code": _code("nostatus"), "name": "缺状态"}
    )
    assert missing.status_code == 400
    assert "body.status" in {item["field"] for item in missing.json()["data"]}

    for bad_status in (2, -1, "active"):
        resp = client.post(
            CLASSES,
            headers=auth_headers,
            json={"code": _code("badstatus"), "name": "状态越界", "status": bad_status},
        )
        assert resp.status_code == 400, bad_status
        fields = {item["field"] for item in resp.json()["data"]}
        assert "body.status" in fields, resp.text


def test_relation_delete_frees_class_and_removes_graph_node(
    client: TestClient,
    db: Session,
    auth_headers: dict[str, str],
    ontology_cleanup: list[str],
) -> None:
    source = _create_class(
        client, auth_headers, ontology_cleanup, code=_code("person"), name="人员"
    )
    target = _create_class(
        client, auth_headers, ontology_cleanup, code=_code("system"), name="系统"
    )
    relation = _create_relation(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("owns"),
        source_id=source["id"],
        target_id=target["id"],
    )

    # 被关系引用的实体类不允许删除
    blocked = client.delete(f"{CLASSES}/{source['id']}", headers=auth_headers)
    assert blocked.status_code == 409
    assert blocked.json()["data"]["relations"] == 1
    assert "关系类型" in blocked.json()["message"]

    deleted = client.delete(f"{RELATIONS}/{relation['id']}", headers=auth_headers)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["data"] == {"deleted": True}

    remaining = client.get(RELATIONS, headers=auth_headers).json()["data"]["items"]
    assert relation["code"] not in {item["code"] for item in remaining}

    audit = db.scalars(
        select(AuditLog).where(
            AuditLog.action == "ontology.relation_delete",
            AuditLog.object_id == relation["id"],
        )
    ).one()
    assert audit.before["code"] == relation["code"]
    assert audit.before["source"] == source["code"]

    # 关系释放后实体类可以删除，图库节点一并摘除
    removed = client.delete(f"{CLASSES}/{source['id']}", headers=auth_headers)
    assert removed.status_code == 200, removed.text
    classes = client.get(CLASSES, headers=auth_headers, params={"include_disabled": True})
    assert source["code"] not in {item["code"] for item in classes.json()["data"]["items"]}
    with graph_session() as graph:
        record = graph.run("MATCH (c:Class {code: $code}) RETURN c", code=source["code"]).single()
    assert record is None

    assert client.delete(f"{CLASSES}/{source['id']}", headers=auth_headers).status_code == 404


def test_class_delete_promotes_children_and_requires_manage(
    client: TestClient,
    auth_headers: dict[str, str],
    role_headers: Callable[[list[str]], dict[str, str]],
    ontology_cleanup: list[str],
) -> None:
    parent = _create_class(client, auth_headers, ontology_cleanup, code=_code("unit"), name="部门")
    child = _create_class(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("team"),
        name="小组",
        parent_id=parent["id"],
    )

    viewer = role_headers(["viewer"])
    assert client.delete(f"{CLASSES}/{parent['id']}", headers=viewer).status_code == 403
    contributor = role_headers(["contributor"])
    assert client.delete(f"{CLASSES}/{parent['id']}", headers=contributor).status_code == 403

    resp = client.delete(f"{CLASSES}/{parent['id']}", headers=auth_headers)
    assert resp.status_code == 200, resp.text

    listed = client.get(CLASSES, headers=auth_headers).json()["data"]["items"]
    survivors = {item["code"]: item for item in listed}
    assert child["code"] in survivors
    assert survivors[child["code"]]["parent_id"] is None


def test_ontology_resync_replays_classes(
    client: TestClient,
    auth_headers: dict[str, str],
    ontology_cleanup: list[str],
) -> None:
    first = _create_class(client, auth_headers, ontology_cleanup, code=_code("doc"), name="文档")
    second = _create_class(client, auth_headers, ontology_cleanup, code=_code("rule"), name="制度")

    with graph_session() as graph:
        graph.run(
            "MATCH (c:Class) WHERE c.code IN $codes DETACH DELETE c",
            codes=[first["code"], second["code"]],
        ).consume()
        gone = graph.run("MATCH (c:Class {code: $code}) RETURN c", code=first["code"]).single()
        assert gone is None

    resp = client.post("/api/v1/ontology/sync", headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()["data"]["projected"] >= 2

    with graph_session() as graph:
        codes = {
            record["c"]["code"]
            for record in graph.run(
                "MATCH (c:Class) WHERE c.code IN $codes RETURN c",
                codes=[first["code"], second["code"]],
            )
        }
    assert codes == {first["code"], second["code"]}


ATTR_USCC = {
    "code": "uscc",
    "name": "统一社会信用代码",
    "type": "string",
    "description": "营业执照上的 18 位登记号，需逐字抄写",
    "hint": "形如 91310000XXXXXXXXXX",
    "examples": ["91310000MA1K35QX8N"],
    "required": True,
}
ATTR_STAGE = {
    "code": "stage",
    "name": "融资轮次",
    "type": "enum",
    "description": "最近一轮融资轮次",
    "enum_values": ["天使轮", "A轮", "B轮"],
}
ATTR_TAGS = {
    "code": "tags",
    "name": "行业标签",
    "type": "array",
    "description": "主营行业标签",
    "items_type": "string",
}


def test_class_attribute_schema_and_identity_keys_roundtrip(
    client: TestClient,
    auth_headers: dict[str, str],
    ontology_cleanup: list[str],
) -> None:
    code = _code("company")
    resp = client.post(
        CLASSES,
        headers=auth_headers,
        json={
            "code": code,
            "name": "公司",
            "status": 0,
            "attributes": {
                "uscc": ATTR_USCC,
                "stage": ATTR_STAGE,
                "tags": ATTR_TAGS,
            },
            "identity_keys": ["uscc"],
        },
    )
    assert resp.status_code == 201, resp.text
    created = resp.json()["data"]
    ontology_cleanup.append(code)

    assert created["identity_keys"] == ["uscc"]
    assert created["attributes"]["uscc"]["required"] is True
    assert created["attributes"]["uscc"]["examples"] == ["91310000MA1K35QX8N"]
    assert created["attributes"]["stage"]["enum_values"] == ["天使轮", "A轮", "B轮"]
    assert created["attributes"]["tags"]["items_type"] == "string"

    # 删掉仍被标识键引用的属性：直接 400，并指明修法
    blocked = client.patch(
        f"{CLASSES}/{created['id']}",
        headers=auth_headers,
        json={"attributes": {"stage": ATTR_STAGE, "tags": ATTR_TAGS}},
    )
    assert blocked.status_code == 400, blocked.text
    assert blocked.json()["data"]["identity_keys"] == ["uscc"]
    assert "标识键" in blocked.json()["message"]

    # 先清标识键再删属性：允许
    allowed = client.patch(
        f"{CLASSES}/{created['id']}",
        headers=auth_headers,
        json={"attributes": {"stage": ATTR_STAGE}, "identity_keys": []},
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["data"]["identity_keys"] == []
    assert set(allowed.json()["data"]["attributes"]) == {"stage"}


def test_class_identity_keys_must_reference_defined_attributes(
    client: TestClient,
    auth_headers: dict[str, str],
    ontology_cleanup: list[str],
) -> None:
    code = _code("company")
    resp = client.post(
        CLASSES,
        headers=auth_headers,
        json={
            "code": code,
            "name": "公司",
            "status": 0,
            "attributes": {"uscc": ATTR_USCC},
            "identity_keys": ["uscc", "reg_no"],
        },
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["data"]["identity_keys"] == ["reg_no"]

    duplicated = client.post(
        CLASSES,
        headers=auth_headers,
        json={
            "code": _code("dup"),
            "name": "重复标识键",
            "status": 0,
            "attributes": {"uscc": ATTR_USCC},
            "identity_keys": ["uscc", "uscc"],
        },
    )
    assert duplicated.status_code == 400
    assert "重复" in duplicated.json()["message"]


def test_class_attribute_schema_rejects_invalid_definitions(
    client: TestClient,
    auth_headers: dict[str, str],
) -> None:
    for attribute in (
        {"code": "note", "name": "备注", "type": "text", "description": "未支持的类型"},
        {"code": "stage", "name": "轮次", "type": "enum", "description": "缺取值"},
        {"code": "tags", "name": "标签", "type": "array", "description": "缺元素类型"},
        {
            "code": "owner",
            "name": "负责人",
            "type": "string",
            "description": "非枚举却声明取值",
            "enum_values": ["a"],
        },
    ):
        resp = client.post(
            CLASSES,
            headers=auth_headers,
            json={
                "code": _code("badattr"),
                "name": "非法属性",
                "status": 0,
                "attributes": {attribute["code"]: attribute},
            },
        )
        assert resp.status_code == 400, resp.text
        fields = {item["field"] for item in resp.json()["data"]}
        assert fields, resp.text


def test_relation_attributes_roundtrip(
    client: TestClient,
    auth_headers: dict[str, str],
    ontology_cleanup: list[str],
) -> None:
    source = _create_class(client, auth_headers, ontology_cleanup, code=_code("company"))
    target = _create_class(client, auth_headers, ontology_cleanup, code=_code("companyb"))

    amount = {
        "code": "amount",
        "name": "投资金额",
        "type": "number",
        "description": "公告披露的投资金额（万元）",
    }
    created = client.post(
        RELATIONS,
        headers=auth_headers,
        json={
            "code": _code("invests"),
            "name": "投资",
            "source_class_id": source["id"],
            "target_class_id": target["id"],
            "status": 0,
            "attributes": {"amount": amount},
        },
    )
    assert created.status_code == 201, created.text
    relation = created.json()["data"]
    ontology_cleanup.append(relation["code"])
    assert relation["attributes"]["amount"]["type"] == "number"

    updated = client.patch(
        f"{RELATIONS}/{relation['id']}",
        headers=auth_headers,
        json={
            "attributes": {
                "amount": amount,
                "round": {
                    "code": "round",
                    "name": "对应轮次",
                    "type": "enum",
                    "description": "该笔投资对应的融资轮次",
                    "enum_values": ["A轮", "B轮"],
                },
            }
        },
    )
    assert updated.status_code == 200, updated.text
    data = updated.json()["data"]
    assert set(data["attributes"]) == {"amount", "round"}
    assert data["version"] > relation["version"]


PERSON_ATTRS = {
    "name": {
        "code": "name",
        "name": "姓名",
        "type": "string",
        "description": "员工姓名",
    },
    "employee_no": {
        "code": "employee_no",
        "name": "工号",
        "type": "string",
        "description": "公司内部工号",
    },
    "company_email": {
        "code": "company_email",
        "name": "公司邮箱",
        "type": "string",
        "description": "公司邮箱地址",
    },
}


def test_attribute_group_crud_and_permissions(
    client: TestClient,
    db: Session,
    auth_headers: dict[str, str],
    role_headers: Callable[[list[str]], dict[str, str]],
    ontology_cleanup: list[str],
    graph_db: None,
) -> None:
    code = _code("personbase")
    group = _create_group(
        client, auth_headers, ontology_cleanup, code=code, attributes=PERSON_ATTRS
    )
    assert group["class_count"] == 0
    assert set(group["attributes"]) == {"name", "employee_no", "company_email"}
    with graph_session() as graph:
        projected = graph.run("MATCH (c:Class {code: $code}) RETURN c", code=code).single()
    assert projected is None

    duplicated = client.post(
        GROUPS,
        headers=auth_headers,
        json={"code": code, "name": "重复组", "attributes": {}, "status": 0},
    )
    assert duplicated.status_code == 409
    assert duplicated.json()["data"]["code"] == code

    viewer = role_headers(["viewer"])
    assert client.get(GROUPS, headers=viewer).status_code == 200
    contributor = role_headers(["contributor"])
    assert (
        client.post(
            GROUPS,
            headers=contributor,
            json={"code": _code("noperm"), "name": "越权", "status": 0},
        ).status_code
        == 403
    )

    renamed = client.patch(
        f"{GROUPS}/{group['id']}",
        headers=auth_headers,
        json={"name": "人员基础信息", "attributes": {**PERSON_ATTRS, "title": {
            "code": "title",
            "name": "职位",
            "type": "string",
            "description": "员工职位",
        }}},
    )
    assert renamed.status_code == 200, renamed.text
    updated = renamed.json()["data"]
    assert updated["name"] == "人员基础信息"
    assert updated["version"] > group["version"]
    assert "title" in updated["attributes"]
    listed_version = client.get(GROUPS, headers=auth_headers).json()["data"]["version"]
    assert listed_version >= updated["version"]

    audit = db.scalars(
        select(AuditLog).where(
            AuditLog.action == "ontology.attribute_group_update",
            AuditLog.object_id == group["id"],
        )
    ).one()
    assert audit.after["version"] == updated["version"]

    deleted = client.delete(f"{GROUPS}/{group['id']}", headers=auth_headers)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["data"] == {"deleted": True}


def _numbered_attributes(count: int) -> dict[str, Any]:
    return {
        f"a{index}": {
            "code": f"a{index}",
            "name": f"属性 {index}",
            "type": "string",
            "description": f"第 {index} 个属性",
        }
        for index in range(count)
    }


def test_classes_share_group_attributes_and_keep_local_attributes(
    client: TestClient,
    db: Session,
    auth_headers: dict[str, str],
    ontology_cleanup: list[str],
) -> None:
    group = _create_group(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("personbase"),
        attributes=PERSON_ATTRS,
    )
    class_a = _create_class(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("dept_a_employee"),
        name="A 部门员工",
        attributes={
            "project_role": {
                "code": "project_role",
                "name": "项目角色",
                "type": "string",
                "description": "A 部门的项目角色",
            }
        },
        attribute_group_ids=[group["id"]],
        identity_keys=["employee_no"],
    )
    class_b = _create_class(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("dept_b_employee"),
        name="B 部门员工",
        attributes={
            "region": {
                "code": "region",
                "name": "区域",
                "type": "string",
                "description": "B 部门负责区域",
            }
        },
        attribute_group_ids=[group["id"]],
    )

    assert set(class_a["attributes"]) == {"project_role"}
    assert set(class_b["attributes"]) == {"region"}
    assert set(class_a["effective_attributes"]) == {
        "name",
        "employee_no",
        "company_email",
        "project_role",
    }
    assert class_a["identity_keys"] == ["employee_no"]
    assert class_a["attribute_groups"][0]["code"] == group["code"]

    # 改组后两个引用类的有效属性都变化，但本地属性不被复制
    changed = client.patch(
        f"{GROUPS}/{group['id']}",
        headers=auth_headers,
        json={
            "attributes": {
                **PERSON_ATTRS,
                "department_code": {
                    "code": "department_code",
                    "name": "部门编码",
                    "type": "string",
                    "description": "组织部门编码",
                },
            }
        },
    )
    assert changed.status_code == 200, changed.text

    listed = client.get(CLASSES, headers=auth_headers).json()["data"]["items"]
    by_code = {item["code"]: item for item in listed}
    for code in (class_a["code"], class_b["code"]):
        assert "department_code" in by_code[code]["effective_attributes"]
    assert set(by_code[class_a["code"]]["attributes"]) == {"project_role"}

    # 只改类名，不应把 effective 属性写回本地
    renamed = client.patch(
        f"{CLASSES}/{class_a['id']}",
        headers=auth_headers,
        json={"name": "A 部门员工（改名）"},
    )
    assert renamed.status_code == 200, renamed.text
    assert set(renamed.json()["data"]["attributes"]) == {"project_role"}

    class_audit = db.scalars(
        select(AuditLog).where(
            AuditLog.action == "ontology.class_update",
            AuditLog.object_id == class_a["id"],
        )
    ).one()
    assert group["code"] in class_audit.after["attribute_groups"]
    assert class_audit.after["effective_attribute_count"] == 5


def test_class_group_conflicts_and_identity_key_reference(
    client: TestClient,
    auth_headers: dict[str, str],
    ontology_cleanup: list[str],
) -> None:
    group = _create_group(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("personbase"),
        attributes=PERSON_ATTRS,
    )
    local_conflict = client.post(
        CLASSES,
        headers=auth_headers,
        json={
            "code": _code("dept_c_employee"),
            "name": "冲突类",
            "status": 0,
            "attributes": {
                "employee_no": {
                    "code": "employee_no",
                    "name": "工号",
                    "type": "string",
                    "description": "本地工号",
                }
            },
            "attribute_group_ids": [group["id"]],
        },
    )
    assert local_conflict.status_code == 409, local_conflict.text

    class_b = _create_class(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("dept_d_employee"),
        attributes={"owner": "string"},
        attribute_group_ids=[group["id"]],
        identity_keys=["employee_no"],
    )

    blocked_detach = client.patch(
        f"{CLASSES}/{class_b['id']}",
        headers=auth_headers,
        json={"attribute_group_ids": []},
    )
    assert blocked_detach.status_code == 409, blocked_detach.text
    assert "identity_keys" in blocked_detach.json()["data"]

    allowed = client.patch(
        f"{CLASSES}/{class_b['id']}",
        headers=auth_headers,
        json={"attribute_group_ids": [], "identity_keys": []},
    )
    assert allowed.status_code == 200, allowed.text
    assert set(allowed.json()["data"]["effective_attributes"]) == {"owner"}

    second_group = _create_group(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("personbase2"),
        attributes=PERSON_ATTRS,
    )
    group_group_conflict = client.post(
        CLASSES,
        headers=auth_headers,
        json={
            "code": _code("dept_e_employee"),
            "name": "冲突类",
            "status": 0,
            "attribute_group_ids": [group["id"], second_group["id"]],
        },
    )
    assert group_group_conflict.status_code == 409, group_group_conflict.text


def test_group_update_prechecks_all_referencing_classes(
    client: TestClient,
    auth_headers: dict[str, str],
    ontology_cleanup: list[str],
) -> None:
    group = _create_group(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("personbase"),
        attributes={
            "name": PERSON_ATTRS["name"],
            "company_email": PERSON_ATTRS["company_email"],
        },
    )
    class_a = _create_class(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("dept_a_employee"),
        attributes={
            "employee_no": {
                "code": "employee_no",
                "name": "工号",
                "type": "string",
                "description": "本地工号",
            }
        },
        attribute_group_ids=[group["id"]],
    )
    _create_class(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("dept_b_employee"),
        attributes={"owner": "string"},
        attribute_group_ids=[group["id"]],
        identity_keys=["name"],
    )

    conflict = client.patch(
        f"{GROUPS}/{group['id']}",
        headers=auth_headers,
        json={
            "attributes": {
                **PERSON_ATTRS,
                "name": PERSON_ATTRS["name"],
                "company_email": PERSON_ATTRS["company_email"],
            }
        },
    )
    assert conflict.status_code == 409, conflict.text
    classes = {item["class_code"] for item in conflict.json()["data"]["classes"]}
    assert class_a["code"] in classes
    assert conflict.json()["data"]["classes"][0]["reason"] == "attribute_conflict"

    # 删除仍被 B 用作标识键的 name，必须拒绝
    remove_identity = client.patch(
        f"{GROUPS}/{group['id']}",
        headers=auth_headers,
        json={"attributes": {"company_email": PERSON_ATTRS["company_email"]}},
    )
    assert remove_identity.status_code == 409, remove_identity.text
    assert any(
        item["reason"] == "identity_key_missing"
        for item in remove_identity.json()["data"]["classes"]
    )
    listed_group = client.get(GROUPS, headers=auth_headers).json()["data"]["items"]
    current = next(item for item in listed_group if item["code"] == group["code"])
    assert "name" in current["attributes"]


def test_group_update_rejects_effective_attribute_limit(
    client: TestClient,
    auth_headers: dict[str, str],
    ontology_cleanup: list[str],
) -> None:
    group = _create_group(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("personbase"),
        attributes=_numbered_attributes(29),
    )
    _create_class(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("dept_limit_employee"),
        attributes={
            "biz_field": {
                "code": "biz_field",
                "name": "业务字段",
                "type": "string",
                "description": "部门自己的业务字段",
            }
        },
        attribute_group_ids=[group["id"]],
    )

    conflict = client.patch(
        f"{GROUPS}/{group['id']}",
        headers=auth_headers,
        json={"attributes": _numbered_attributes(30)},
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["data"]["classes"][0]["reason"] == "too_many_attributes"


def test_group_delete_and_disable_require_detach(
    client: TestClient,
    auth_headers: dict[str, str],
    ontology_cleanup: list[str],
) -> None:
    group = _create_group(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("personbase"),
        attributes=PERSON_ATTRS,
    )
    class_a = _create_class(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("dept_a_employee"),
        attributes={"owner": "string"},
        attribute_group_ids=[group["id"]],
    )

    blocked_delete = client.delete(f"{GROUPS}/{group['id']}", headers=auth_headers)
    assert blocked_delete.status_code == 409
    assert class_a["code"] in blocked_delete.json()["data"]["classes"]

    blocked_disable = client.patch(
        f"{GROUPS}/{group['id']}", headers=auth_headers, json={"status": 1}
    )
    assert blocked_disable.status_code == 409

    detached = client.patch(
        f"{CLASSES}/{class_a['id']}",
        headers=auth_headers,
        json={"attribute_group_ids": []},
    )
    assert detached.status_code == 200, detached.text

    disabled = client.patch(
        f"{GROUPS}/{group['id']}", headers=auth_headers, json={"status": 1}
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["data"]["status"] == 1
    deleted = client.delete(f"{GROUPS}/{group['id']}", headers=auth_headers)
    assert deleted.status_code == 200, deleted.text

    # 删除实体类时关联表应级联清理，之后组可以正常删除
    second_group = _create_group(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("personbase2"),
        attributes=PERSON_ATTRS,
    )
    linked_class = _create_class(
        client,
        auth_headers,
        ontology_cleanup,
        code=_code("dept_link_employee"),
        attributes={"owner": "string"},
        attribute_group_ids=[second_group["id"]],
    )
    removed_class = client.delete(f"{CLASSES}/{linked_class['id']}", headers=auth_headers)
    assert removed_class.status_code == 200, removed_class.text
    removed_group = client.delete(
        f"{GROUPS}/{second_group['id']}", headers=auth_headers
    )
    assert removed_group.status_code == 200, removed_group.text


def test_legacy_attribute_format_upgrades_to_schema(
    client: TestClient,
    auth_headers: dict[str, str],
    ontology_cleanup: list[str],
) -> None:
    """旧格式 {"type":"string"} 与字符串简写都能保存，读回来是完整定义。"""
    code = _code("legacy")
    created = client.post(
        CLASSES,
        headers=auth_headers,
        json={
            "code": code,
            "name": "存量实体类",
            "attributes": {
                "owner": {"type": "string"},
                "stage": "阶段",
            },
            "status": 0,
        },
    )
    assert created.status_code == 201, created.text
    ontology_cleanup.append(code)
    attributes = created.json()["data"]["attributes"]

    assert attributes["owner"]["name"] == "owner"
    assert attributes["owner"]["description"] == "owner"
    assert attributes["owner"]["required"] is False
    assert attributes["stage"] == {
        "code": "stage",
        "name": "stage",
        "type": "string",
        "description": "阶段",
        "examples": [],
        "required": False,
        "hint": None,
        "enum_values": None,
        "items_type": None,
    }

    # 列表里既有一批历史行，读取不能因为某条老定义不完整而整体 500
    listed = client.get(CLASSES, headers=auth_headers)
    assert listed.status_code == 200, listed.text
    row = next(item for item in listed.json()["data"]["items"] if item["code"] == code)
    assert row["attributes"]["stage"]["description"] == "阶段"
