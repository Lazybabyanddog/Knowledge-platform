"""FAQ 领域的纯逻辑：问法规范化、哈希与候选准入判定。"""

from __future__ import annotations

import hashlib
import re
from enum import StrEnum

from app.domain.enums import QaReason
from app.domain.qa_triage import has_hard_reason

_PUNCTUATION_MAP = str.maketrans(
    {
        "，": ",",
        "。": ".",
        "！": "!",
        "？": "?",
        "；": ";",
        "：": ":",
        "（": "(",
        "）": ")",
        "【": "[",
        "】": "]",
        "《": "<",
        "》": ">",
        "“": '"',
        "”": '"',
        "‘": "'",
        "’": "'",
    }
)
_WHITESPACE = re.compile(r"\s+")


class FaqEntryStatus(StrEnum):
    PUBLISHED = "published"
    OFFLINE = "offline"


class FaqCandidateStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    REJECTED = "rejected"


class FaqMatchType(StrEnum):
    EXACT = "exact"
    SEMANTIC = "semantic"


def normalize_question(question: str) -> str:
    """统一标点、折叠空白并转小写；写入别名与命中查询必须共用此规则。"""
    text = (question or "").translate(_PUNCTUATION_MAP)
    return _WHITESPACE.sub(" ", text).strip().lower()


def question_hash(normalized_question: str) -> str:
    return hashlib.sha256(normalized_question.encode("utf-8")).hexdigest()


def is_eligible_qa_record(*, answer_status: str, reasons: list[str] | None) -> bool:
    """只有正常完成且无硬信号、无点踩的问答才能进入高频候选统计。"""
    if answer_status != "completed":
        return False
    current = set(reasons or [])
    if QaReason.USER_DISLIKE.value in current:
        return False
    return not has_hard_reason(current)
