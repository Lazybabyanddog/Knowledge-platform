from app.core.config import Settings


def test_faq_config_defaults() -> None:
    settings = Settings(_env_file=None)

    assert settings.faq_enabled is False
    assert settings.faq_window_days == 30
    assert settings.faq_cluster_similarity == 0.95
    assert settings.faq_min_hit_count == 5
    assert settings.faq_match_similarity == 0.95
    assert settings.faq_cache_ttl_seconds == 3600
    assert settings.faq_cache_version == "v1"
    assert settings.faq_candidate_schedule == "15 2 * * *"


def test_faq_config_can_be_overridden_by_env(monkeypatch) -> None:
    monkeypatch.setenv("FAQ_ENABLED", "true")
    monkeypatch.setenv("FAQ_MIN_HIT_COUNT", "8")
    monkeypatch.setenv("FAQ_CACHE_VERSION", "v2")

    settings = Settings(_env_file=None)

    assert settings.faq_enabled is True
    assert settings.faq_min_hit_count == 8
    assert settings.faq_cache_version == "v2"
