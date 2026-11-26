from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text

from app.core.config import settings
from app.domain.faq import FaqCandidateStatus
from app.infra.db.models import AppUser
from app.infra.db.models.faq import FaqCandidate
from app.infra.db.models.qa import QaRecord
from app.infra.db.repositories.faq_repository import FaqRepository
from app.services.faq_candidate_service import FaqCandidateService


def _purge(db) -> None:  # noqa: ANN001
    pattern = "%重置密码%"
    db.execute(
        text(
            "DELETE FROM qa_issue_event WHERE issue_id IN "
            "(SELECT id FROM qa_issue WHERE representative_question LIKE :question)"
        ),
        {"question": pattern},
    )
    db.execute(
        text(
            "DELETE FROM qa_issue_record WHERE issue_id IN "
            "(SELECT id FROM qa_issue WHERE representative_question LIKE :question)"
        ),
        {"question": pattern},
    )
    db.execute(
        text("DELETE FROM qa_issue WHERE representative_question LIKE :question"),
        {"question": pattern},
    )
    db.execute(
        text("DELETE FROM faq_candidate WHERE representative_question LIKE :question"),
        {"question": "%重置密码%"},
    )
    db.execute(
        text("DELETE FROM qa_record WHERE question LIKE :question"), {"question": "%重置密码%"}
    )
    db.commit()


def test_generate_creates_candidate_from_semantic_cluster(db, monkeypatch) -> None:  # noqa: ANN001
    _purge(db)
    monkeypatch.setattr(settings, "faq_min_hit_count", 5)
    monkeypatch.setattr(settings, "faq_cluster_similarity", 0.95)

    admin = db.query(AppUser).filter(AppUser.username == settings.seed_admin_username).one()
    now = datetime.now(timezone.utc)
    vector = [0.0] * 1024
    vector[0] = 1.0

    for index in range(5):
        db.add(
            QaRecord(
                workspace_id=admin.workspace_id,
                user_id=admin.id,
                question=f"如何重置密码？问法{index}",
                question_vec=vector,
                answer="在个人中心点击重置密码。[1]",
                answer_status="completed",
                sources=[{"document_id": "00000000-0000-0000-0000-000000000001", "score": 0.9}],
                hit_count=1,
                top_score=0.9,
                last_score=0.9,
                reasons=[],
                sensitivity="public",
                elapsed_ms=10,
                started_at=now,
                finished_at=now,
                created_at=now,
            )
        )
    db.commit()

    service = FaqCandidateService(db)
    touched = service.generate(window_start=now - timedelta(days=1))

    assert touched == 1
    candidates = list(
        db.scalars(
            select(FaqCandidate).where(
                FaqCandidate.workspace_id == admin.workspace_id,
                FaqCandidate.sensitivity == "public",
            )
        )
    )
    assert len(candidates) == 1
    assert candidates[0].hit_count == 5
    assert candidates[0].status == FaqCandidateStatus.DRAFT.value
    assert "重置密码" in candidates[0].representative_question

    repo = FaqRepository(db)
    assert repo.find_candidate_by_key(
        admin.workspace_id,
        "public",
        now - timedelta(days=1),
        candidates[0].representative_hash,
    ) is not None

    _purge(db)
