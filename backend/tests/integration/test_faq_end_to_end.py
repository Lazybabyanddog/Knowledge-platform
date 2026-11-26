import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text

from app.core.config import settings
from app.infra.cache.faq_cache import FaqCache
from app.infra.db.models import AppUser
from app.infra.db.models.faq import FaqHitLog
from app.infra.db.models.qa import QaRecord
from app.services.faq_candidate_service import FaqCandidateService

QUESTION = "FAQ 端到端测试：如何重置密码？"
CANDIDATES = "/api/v1/faq-candidates"
ENTRIES = "/api/v1/faq"
ASK = "/api/v1/retrieval/ask"


class FakeRedis:
    def __init__(self) -> None:
        self.strings: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}

    def get(self, key: str) -> str | None:
        return self.strings.get(key)

    def setex(self, key: str, ttl: int, value: str) -> None:  # noqa: ARG002
        self.strings[key] = value

    def sadd(self, key: str, member: str) -> None:
        self.sets.setdefault(key, set()).add(member)

    def smembers(self, key: str) -> set[str]:
        return set(self.sets.get(key, set()))

    def delete(self, *keys: str) -> None:
        for key in keys:
            self.strings.pop(key, None)
            self.sets.pop(key, None)


def _purge(db) -> None:  # noqa: ANN001
    pattern = "%FAQ 端到端测试%"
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
        text(
            "DELETE FROM faq_hit_log WHERE faq_id IN "
            "(SELECT id FROM faq_entry WHERE question LIKE :question)"
        ),
        {"question": pattern},
    )
    db.execute(
        text(
            "DELETE FROM faq_alias WHERE faq_id IN "
            "(SELECT id FROM faq_entry WHERE question LIKE :question)"
        ),
        {"question": pattern},
    )
    db.execute(text("DELETE FROM faq_entry WHERE question LIKE :question"), {"question": pattern})
    db.execute(
        text("DELETE FROM faq_candidate WHERE representative_question LIKE :question"),
        {"question": pattern},
    )
    db.execute(text("DELETE FROM qa_record WHERE question LIKE :question"), {"question": pattern})
    db.commit()


def test_full_faq_flow(client, auth_headers, db, monkeypatch) -> None:  # noqa: ANN001
    _purge(db)
    monkeypatch.setattr(settings, "faq_enabled", True)
    monkeypatch.setattr(
        "app.api.v1.retrieval.FaqCache",
        lambda: FaqCache(FakeRedis(), version=f"e2e-{uuid.uuid4().hex[:8]}"),
    )

    admin = db.query(AppUser).filter(AppUser.username == settings.seed_admin_username).one()
    now = datetime.now(UTC)
    vector = [0.0] * 1024
    vector[0] = 1.0
    for _ in range(5):
        db.add(
            QaRecord(
                workspace_id=admin.workspace_id,
                user_id=admin.id,
                question=QUESTION,
                question_vec=vector,
                answer="在个人中心点击重置密码。[1]",
                answer_status="completed",
                sources=[{"index": 1, "title": "账号手册", "snippet": "重置密码入口"}],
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

    touched = FaqCandidateService(db).generate(window_start=now - timedelta(days=1))
    assert touched >= 1
    db.commit()

    candidates = client.get(CANDIDATES, headers=auth_headers).json()["data"]["items"]
    candidate = next(
        item for item in candidates if QUESTION in item["representative_question"]
    )
    published = client.post(
        f"{CANDIDATES}/{candidate['id']}/publish", headers=auth_headers, json={"aliases": []}
    )
    assert published.status_code == 200, published.text
    faq_id = published.json()["data"]["id"]

    first = client.post(ASK, headers=auth_headers, json={"question": QUESTION})
    assert first.status_code == 200, first.text
    assert f'"faq_id": "{faq_id}"' in first.text
    assert "在个人中心点击重置密码" in first.text

    db.rollback()
    logs = db.scalars(select(FaqHitLog.id).where(FaqHitLog.faq_id == uuid.UUID(faq_id))).all()
    assert logs

    offline = client.post(f"{ENTRIES}/{faq_id}/offline", headers=auth_headers)
    assert offline.status_code == 200, offline.text

    second = client.post(ASK, headers=auth_headers, json={"question": QUESTION})
    assert second.status_code == 200, second.text
    assert '"faq_id"' not in second.text
    assert '"qa_record_id"' in second.text

    _purge(db)
