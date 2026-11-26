"""FAQ 候选与条目的请求/响应模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

FaqStatusLiteral = Literal["published", "offline"]
FaqCandidateStatusLiteral = Literal["draft", "published", "rejected"]
FaqMatchTypeLiteral = Literal["exact", "semantic"]


class FaqSourceItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    index: int = 0
    document_id: str | None = None
    chunk_id: str | None = None
    title: str | None = None
    snippet: str | None = None
    score: float | None = None
    sensitivity: str | None = None


class FaqCandidateItem(BaseModel):
    id: str
    representative_question: str
    answer: str
    sources: list[FaqSourceItem] = Field(default_factory=list)
    hit_count: int
    dislike_count: int
    status: FaqCandidateStatusLiteral
    sensitivity: str
    first_seen_at: datetime
    last_seen_at: datetime


class FaqCandidateListResponse(BaseModel):
    items: list[FaqCandidateItem]
    total: int
    page: int
    page_size: int


class FaqCandidateUpdateRequest(BaseModel):
    representative_question: str | None = Field(default=None, max_length=500)
    answer: str | None = None
    sources: list[FaqSourceItem] | None = None


class FaqPublishRequest(BaseModel):
    question: str | None = Field(default=None, max_length=500)
    answer: str | None = None
    sources: list[FaqSourceItem] | None = None
    aliases: list[str] = Field(default_factory=list, max_length=20)


class FaqRejectRequest(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class FaqReopenRequest(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class FaqEntryItem(BaseModel):
    id: str
    question: str
    answer: str
    sources: list[FaqSourceItem] = Field(default_factory=list)
    status: FaqStatusLiteral
    version: int
    sensitivity: str
    stale_reason: str | None = None
    published_at: datetime | None = None
    updated_at: datetime


class FaqEntryListResponse(BaseModel):
    items: list[FaqEntryItem]
    total: int
    page: int
    page_size: int


class FaqEntryUpdateRequest(BaseModel):
    answer: str | None = None
    sources: list[FaqSourceItem] | None = None


class FaqAliasRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)


class FaqAliasItem(BaseModel):
    id: str
    question: str
    normalized_question: str
    question_hash: str
    has_vector: bool
    created_at: datetime


class FaqEntryDetail(FaqEntryItem):
    aliases: list[FaqAliasItem] = Field(default_factory=list)


class FaqHitLogItem(BaseModel):
    id: str
    faq_id: str
    match_type: FaqMatchTypeLiteral
    question: str
    user_id: str | None = None
    created_at: datetime


class FaqHitLogListResponse(BaseModel):
    items: list[FaqHitLogItem]
    total: int
    page: int
    page_size: int
