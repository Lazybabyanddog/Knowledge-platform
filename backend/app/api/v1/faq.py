"""FAQ 候选治理与已发布条目管理接口。

全部需要 ``qa:manage``；普通使用者只通过 ``/retrieval/ask`` 命中已发布 FAQ。
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.deps import Principal, client_ip, require_permission
from app.domain.policies import Permission
from app.infra.db.session import get_db
from app.schemas.faq import (
    FaqAliasRequest,
    FaqCandidateListResponse,
    FaqCandidateUpdateRequest,
    FaqEntryDetail,
    FaqEntryListResponse,
    FaqEntryUpdateRequest,
    FaqHitLogListResponse,
    FaqPublishRequest,
    FaqRejectRequest,
    FaqReopenRequest,
)
from app.services.faq_service import FaqService

DbSession = Annotated[Session, Depends(get_db)]
FaqManager = Annotated[Principal, Depends(require_permission(Permission.QA_MANAGE))]

candidates_router = APIRouter(prefix="/faq-candidates", tags=["FAQ 候选"])
entries_router = APIRouter(prefix="/faq", tags=["FAQ 管理"])


def _sources(payload: list | None) -> list[dict] | None:  # noqa: ANN001
    if payload is None:
        return None
    return [item.model_dump() for item in payload]


@candidates_router.get("", response_model=FaqCandidateListResponse, summary="FAQ 候选列表")
def list_candidates(
    principal: FaqManager,
    db: DbSession,
    status: Annotated[str | None, Query(description="draft / published / rejected")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> FaqCandidateListResponse:
    items, total = FaqService(db).list_candidates(
        principal, status=status, page=page, page_size=page_size
    )
    return FaqCandidateListResponse(items=items, total=total, page=page, page_size=page_size)


@candidates_router.get("/{candidate_id}", summary="FAQ 候选详情")
def get_candidate(candidate_id: uuid.UUID, principal: FaqManager, db: DbSession) -> dict:
    return FaqService(db).get_candidate(principal, candidate_id)


@candidates_router.put("/{candidate_id}", summary="编辑 FAQ 候选")
def update_candidate(
    candidate_id: uuid.UUID,
    payload: FaqCandidateUpdateRequest,
    principal: FaqManager,
    db: DbSession,
) -> dict:
    result = FaqService(db).update_candidate(
        principal,
        candidate_id,
        representative_question=payload.representative_question,
        answer=payload.answer,
        sources=_sources(payload.sources),
    )
    db.commit()
    return result


@candidates_router.post("/{candidate_id}/publish", response_model=FaqEntryDetail, summary="确认并发布 FAQ")
def publish_candidate(
    candidate_id: uuid.UUID,
    payload: FaqPublishRequest,
    request: Request,
    principal: FaqManager,
    db: DbSession,
) -> FaqEntryDetail:
    service = FaqService(db)
    result = service.publish_candidate(
        principal,
        candidate_id,
        question=payload.question,
        answer=payload.answer,
        sources=_sources(payload.sources),
        aliases=payload.aliases,
        ip=client_ip(request),
    )
    db.commit()
    return FaqEntryDetail(**service.get_entry(principal, uuid.UUID(result["id"])))


@candidates_router.post("/{candidate_id}/reject", summary="驳回 FAQ 候选")
def reject_candidate(
    candidate_id: uuid.UUID,
    payload: FaqRejectRequest,
    request: Request,
    principal: FaqManager,
    db: DbSession,
) -> dict:
    result = FaqService(db).reject_candidate(
        principal, candidate_id, note=payload.note, ip=client_ip(request)
    )
    db.commit()
    return result


@candidates_router.post("/{candidate_id}/reopen", summary="重开 FAQ 候选")
def reopen_candidate(
    candidate_id: uuid.UUID,
    payload: FaqReopenRequest,
    request: Request,
    principal: FaqManager,
    db: DbSession,
) -> dict:
    result = FaqService(db).reopen_candidate(
        principal, candidate_id, note=payload.note, ip=client_ip(request)
    )
    db.commit()
    return result


@entries_router.get("", response_model=FaqEntryListResponse, summary="已发布 FAQ 列表")
def list_entries(
    principal: FaqManager,
    db: DbSession,
    status: Annotated[str | None, Query(description="published / offline")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> FaqEntryListResponse:
    items, total = FaqService(db).list_entries(
        principal, status=status, page=page, page_size=page_size
    )
    return FaqEntryListResponse(items=items, total=total, page=page, page_size=page_size)


@entries_router.get("/{faq_id}", response_model=FaqEntryDetail, summary="FAQ 详情")
def get_entry(faq_id: uuid.UUID, principal: FaqManager, db: DbSession) -> FaqEntryDetail:
    return FaqEntryDetail(**FaqService(db).get_entry(principal, faq_id))


@entries_router.put("/{faq_id}", response_model=FaqEntryDetail, summary="编辑 FAQ 答案")
def update_entry(
    faq_id: uuid.UUID,
    payload: FaqEntryUpdateRequest,
    request: Request,
    principal: FaqManager,
    db: DbSession,
) -> FaqEntryDetail:
    service = FaqService(db)
    result = service.update_entry(
        principal,
        faq_id,
        answer=payload.answer,
        sources=_sources(payload.sources),
        ip=client_ip(request),
    )
    db.commit()
    return FaqEntryDetail(**service.get_entry(principal, faq_id))


@entries_router.post("/{faq_id}/offline", response_model=FaqEntryDetail, summary="下架 FAQ")
def offline_entry(
    faq_id: uuid.UUID, request: Request, principal: FaqManager, db: DbSession
) -> FaqEntryDetail:
    service = FaqService(db)
    service.offline_entry(principal, faq_id, ip=client_ip(request))
    db.commit()
    return FaqEntryDetail(**service.get_entry(principal, faq_id))


@entries_router.post("/{faq_id}/publish", response_model=FaqEntryDetail, summary="重新发布 FAQ")
def republish_entry(
    faq_id: uuid.UUID, request: Request, principal: FaqManager, db: DbSession
) -> FaqEntryDetail:
    service = FaqService(db)
    service.republish_entry(principal, faq_id, ip=client_ip(request))
    db.commit()
    return FaqEntryDetail(**service.get_entry(principal, faq_id))


@entries_router.post("/{faq_id}/aliases", response_model=FaqEntryDetail, summary="新增 FAQ 别名")
def add_alias(
    faq_id: uuid.UUID,
    payload: FaqAliasRequest,
    request: Request,
    principal: FaqManager,
    db: DbSession,
) -> FaqEntryDetail:
    service = FaqService(db)
    service.add_alias(principal, faq_id, payload.question, ip=client_ip(request))
    db.commit()
    return FaqEntryDetail(**service.get_entry(principal, faq_id))


@entries_router.delete(
    "/{faq_id}/aliases/{alias_id}", response_model=FaqEntryDetail, summary="删除 FAQ 别名"
)
def delete_alias(
    faq_id: uuid.UUID,
    alias_id: uuid.UUID,
    request: Request,
    principal: FaqManager,
    db: DbSession,
) -> FaqEntryDetail:
    service = FaqService(db)
    service.delete_alias(principal, faq_id, alias_id, ip=client_ip(request))
    db.commit()
    return FaqEntryDetail(**service.get_entry(principal, faq_id))


@entries_router.get(
    "/{faq_id}/hit-logs", response_model=FaqHitLogListResponse, summary="FAQ 命中日志"
)
def list_hit_logs(
    faq_id: uuid.UUID,
    principal: FaqManager,
    db: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> FaqHitLogListResponse:
    items, total = FaqService(db).list_hit_logs(
        principal, faq_id, page=page, page_size=page_size
    )
    return FaqHitLogListResponse(items=items, total=total, page=page, page_size=page_size)


__all__ = ["candidates_router", "entries_router"]
