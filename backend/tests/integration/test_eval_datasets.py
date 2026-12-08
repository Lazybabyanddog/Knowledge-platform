"""评测数据集接口集成测试：需 PostgreSQL 与 Redis 已就绪。

覆盖：创建/详情/列表、样本新增（含无答案样本）、批量导入（合法行入库、非法行隔离）、
以及样本变更后数据集版本递增与样本计数。
"""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient


def _data(resp):  # noqa: ANN001, ANN202
    body = resp.json()
    return body.get("data", body)


def test_eval_dataset_crud_and_import(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    name = f"eval_ds_{uuid.uuid4().hex[:8]}"
    created = client.post("/api/v1/eval/datasets", headers=auth_headers, json={"name": name})
    assert created.status_code == 200, created.text
    dataset = _data(created)
    dataset_id = dataset["id"]
    assert dataset["version"] == 1
    assert dataset["sample_count"] == 0

    try:
        listed = client.get(
            "/api/v1/eval/datasets", headers=auth_headers, params={"name": name}
        )
        assert listed.status_code == 200, listed.text
        assert any(item["id"] == dataset_id for item in _data(listed)["items"])

        # 事实性样本：标准答案必填
        factual = client.post(
            f"/api/v1/eval/datasets/{dataset_id}/samples",
            headers=auth_headers,
            json={"question": "等待期多少天？", "question_type": "factual", "reference": "90 天"},
        )
        assert factual.status_code == 200, factual.text
        assert _data(factual)["reference"] == "90 天"

        # 无答案样本：标准答案为空，回填为 None
        no_answer = client.post(
            f"/api/v1/eval/datasets/{dataset_id}/samples",
            headers=auth_headers,
            json={"question": "火星理赔条件？", "question_type": "no_answer"},
        )
        assert no_answer.status_code == 200, no_answer.text
        assert _data(no_answer)["reference"] is None

        # 批量导入：2 合法 + 1 非法（question_type 非法）
        imported = client.post(
            f"/api/v1/eval/datasets/{dataset_id}/samples/import",
            headers=auth_headers,
            json={
                "rows": [
                    {"question": "多条件问题", "question_type": "multi_condition", "reference": "A"},
                    {"question": "多跳问题", "question_type": "multi_hop", "reference": "B"},
                    {"question": "坏行", "question_type": "not_a_type", "reference": "C"},
                ]
            },
        )
        assert imported.status_code == 200, imported.text
        result = _data(imported)
        assert result["created"] == 2
        assert len(result["errors"]) == 1
        assert result["errors"][0]["row_index"] == 3

        # 样本变更后版本递增，计数为活跃样本数（4）
        detail = client.get(f"/api/v1/eval/datasets/{dataset_id}", headers=auth_headers)
        assert detail.status_code == 200, detail.text
        final = _data(detail)
        assert final["sample_count"] == 4
        assert final["version"] >= 4
    finally:
        client.delete(f"/api/v1/eval/datasets/{dataset_id}", headers=auth_headers)
