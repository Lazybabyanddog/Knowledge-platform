from app.domain.enums import QaReason
from app.domain.faq import is_eligible_qa_record, normalize_question, question_hash


def test_normalize_question_unifies_whitespace_punctuation_and_case() -> None:
    assert normalize_question("  如何  重置密码？ ") == "如何 重置密码?"
    assert normalize_question("FAQ 是什么？") == normalize_question("faq 是什么?")
    assert normalize_question("如何重置密码。") == "如何重置密码."
    assert normalize_question("") == ""


def test_question_hash_is_stable_for_equivalent_questions() -> None:
    first = question_hash(normalize_question("  如何  重置密码？ "))
    second = question_hash(normalize_question("如何 重置密码?"))
    other = question_hash(normalize_question("如何申请报销？"))

    assert first == second
    assert first != other
    assert len(first) == 64


def test_only_clean_completed_records_are_eligible() -> None:
    assert is_eligible_qa_record(answer_status="completed", reasons=[])
    assert not is_eligible_qa_record(answer_status="streaming", reasons=[])
    assert not is_eligible_qa_record(
        answer_status="completed", reasons=[QaReason.NO_HIT.value]
    )
    assert not is_eligible_qa_record(
        answer_status="completed", reasons=[QaReason.USER_DISLIKE.value]
    )
