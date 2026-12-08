"""人工复核流程集成测试：入队、四维评分、一票否决与高价值样本回流。

直接构造结果行（不跑真实指标），聚焦复核编排逻辑。
"""

from __future__ import annotations

import uuid

from app.core.deps import Principal
from app.domain.enums import EvalQuestionType, EvalReviewStatus
from app.infra.db.models import AppUser
from app.infra.db.models.eval import EvalDataset, EvalResult, EvalTask
from app.infra.db.repositories import EvalSampleRepository, UserRepository
from app.infra.db.session import SessionLocal
from app.schemas.eval import (
    EvalDatasetCreateRequest,
    EvalReviewSubmitRequest,
    EvalSampleCreateRequest,
)
from app.services.eval_dataset_service import EvalDatasetService
from app.services.eval_executor import EvalRunConfig
from app.services.eval_review_service import EvalReviewService


def _admin_principal(db) -> Principal:  # noqa: ANN001
    admin = db.query(AppUser).filter(AppUser.username == "admin").first()
    assert admin is not None
    roles, perms = UserRepository(db).list_roles_and_permissions(admin.id)
    return Principal(user=admin, roles=roles, permissions=frozenset(perms))


def test_review_queue_veto_and_promote() -> None:
    db = SessionLocal()
    dataset_uuid: uuid.UUID | None = None
    target_uuid: uuid.UUID | None = None
    try:
        principal = _admin_principal(db)
        ds_service = EvalDatasetService(db)
        dataset = ds_service.create_dataset(
            principal, EvalDatasetCreateRequest(name=f"rv_{uuid.uuid4().hex[:6]}")
        )
        dataset_uuid = uuid.UUID(dataset.id)
        target = ds_service.create_dataset(
            principal, EvalDatasetCreateRequest(name=f"tg_{uuid.uuid4().hex[:6]}")
        )
        target_uuid = uuid.UUID(target.id)
        sample = ds_service.add_sample(
            principal,
            dataset_uuid,
            EvalSampleCreateRequest(
                question="高风险理赔时效？", question_type="factual", reference="3 个工作日"
            ),
        )

        task = EvalTask(
            workspace_id=principal.user.workspace_id,
            dataset_id=dataset_uuid,
            dataset_version=dataset.version,
            status="succeeded",
            config_snapshot={},
            stats={"attempt": 1},
            created_by=principal.user_id,
        )
        db.add(task)
        db.flush()
        result = EvalResult(
            task_id=task.id,
            sample_id=uuid.UUID(sample.id),
            workspace_id=principal.user.workspace_id,
            question="高风险理赔时效？",
            question_type=EvalQuestionType.FACTUAL.value,
            reference="3 个工作日",
            reference_complete=True,
            risk_level="high",
            status="succeeded",
            response="3 个工作日",
            retrieved_contexts=[],
            scores={"faithfulness": 0.95},
        )
        db.add(result)
        db.commit()

        config = EvalRunConfig.from_snapshot({})
        service = EvalReviewService(db)
        service.assign_queue([result], config)
        db.commit()

        # 高风险样本必须入队（即使分数很高）
        assert result.review_status == EvalReviewStatus.PENDING.value
        assert result.review_priority == "high"

        # 一票否决优先于四维总分
        review, promoted = service.submit_review(
            principal,
            result.id,
            EvalReviewSubmitRequest(
                human_scores={"correctness": 2, "completeness": 2, "relevance": 2, "usability": 2},
                veto=True,
            ),
        )
        assert review.verdict == EvalReviewStatus.FAILED.value
        assert result.review_status == EvalReviewStatus.FAILED.value
        assert promoted is False

        # 复核通过并回流到目标数据集
        review2, promoted2 = service.submit_review(
            principal,
            result.id,
            EvalReviewSubmitRequest(
                human_scores={"correctness": 2, "completeness": 2, "relevance": 2, "usability": 2},
                veto=False,
                promote_to_dataset=True,
                target_dataset_id=target_uuid,
            ),
        )
        assert review2.verdict == EvalReviewStatus.PASSED.value
        assert promoted2 is True
        assert len(EvalSampleRepository(db).list_active(target_uuid)) >= 1
    finally:
        try:
            for ds_id in (dataset_uuid, target_uuid):
                if ds_id is not None:
                    obj = db.get(EvalDataset, ds_id)
                    if obj is not None:
                        db.delete(obj)
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
        db.close()
