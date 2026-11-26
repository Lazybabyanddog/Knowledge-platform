from app.core.config import settings
from app.workers.celery_app import celery_app
from app.workers.tasks import generate_faq_candidates


class DummySession:
    def close(self) -> None:
        return None


def test_faq_generation_task_is_registered_and_scheduled() -> None:
    assert "faq.generate_candidates" in celery_app.tasks
    assert "faq-generate-candidates" in celery_app.conf.beat_schedule
    assert celery_app.conf.beat_schedule["faq-generate-candidates"]["task"] == (
        "faq.generate_candidates"
    )
    assert celery_app.conf.task_routes["faq.generate_candidates"] == {"queue": "parse"}


def test_faq_generation_task_skips_when_disabled(monkeypatch) -> None:
    monkeypatch.setattr(settings, "faq_enabled", False)

    def _unexpected_session():  # noqa: ANN202
        raise AssertionError("关闭开关时不应创建数据库会话")

    monkeypatch.setattr("app.workers.tasks.SessionLocal", _unexpected_session)
    assert generate_faq_candidates() == 0


def test_faq_generation_task_runs_service(monkeypatch) -> None:
    monkeypatch.setattr(settings, "faq_enabled", True)
    monkeypatch.setattr("app.workers.tasks.SessionLocal", DummySession)
    monkeypatch.setattr(
        "app.services.faq_candidate_service.FaqCandidateService.generate",
        lambda self: 2,
    )

    assert generate_faq_candidates() == 2
