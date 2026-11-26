from app.infra.db.base import Base
from app.infra.db.models import (
    FaqAlias,
    FaqCandidate,
    FaqEntry,
    FaqHitLog,
    FaqSourceDocument,
)


def test_faq_tables_are_registered() -> None:
    expected = {
        "faq_entry",
        "faq_alias",
        "faq_candidate",
        "faq_hit_log",
        "faq_source_document",
    }
    assert expected.issubset(set(Base.metadata.tables))


def test_faq_alias_lookup_is_unique_per_scope() -> None:
    constraints = {c.name for c in FaqAlias.__table__.constraints}
    assert "uq_faq_alias_lookup" in constraints


def test_faq_models_use_expected_table_names() -> None:
    assert FaqEntry.__tablename__ == "faq_entry"
    assert FaqAlias.__tablename__ == "faq_alias"
    assert FaqCandidate.__tablename__ == "faq_candidate"
    assert FaqHitLog.__tablename__ == "faq_hit_log"
    assert FaqSourceDocument.__tablename__ == "faq_source_document"
