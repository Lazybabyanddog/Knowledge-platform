"""FAQ 业务服务：候选确认、发布、下架、别名维护与命中留痕。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import Principal
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.domain.enums import AuditAction
from app.domain.faq import (
    FaqCandidateStatus,
    FaqEntryStatus,
    FaqMatchType,
    normalize_question,
    question_hash,
)
from app.domain.visibility import allowed_sensitivities, highest_sensitivity
from app.infra.cache.faq_cache import FaqCache
from app.infra.db.models.faq import FaqAlias, FaqCandidate, FaqEntry, FaqHitLog
from app.infra.db.repositories.faq_repository import FaqRepository
from app.infra.llm import provider
from app.services.audit_service import AuditService


def mark_faqs_stale_by_document(db: Session, document_id: uuid.UUID, reason: str) -> int:
    """来源文档变化时标记 FAQ 可能过期，不改发布状态、不主动清缓存。"""
    repository = FaqRepository(db)
    entries = repository.list_entries_for_document(document_id)
    for entry in entries:
        entry.stale_reason = reason[:64]
    db.flush()
    return len(entries)


def _document_ids(sources: list[dict[str, Any]] | None) -> list[uuid.UUID]:
    result: list[uuid.UUID] = []
    for source in sources or []:
        raw = source.get("document_id")
        if not raw:
            continue
        try:
            result.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    return result


class FaqService:
    def __init__(self, db: Session, cache: FaqCache | None = None) -> None:
        self.db = db
        self.repo = FaqRepository(db)
        self.audit = AuditService(db)
        self.cache = cache or FaqCache()

    def _scope(self, principal: Principal) -> tuple[uuid.UUID, list[str]]:
        return principal.user.workspace_id, allowed_sensitivities(principal)

    def _get_candidate(
        self, principal: Principal, candidate_id: uuid.UUID
    ) -> FaqCandidate:
        workspace_id, sensitivities = self._scope(principal)
        candidate = self.repo.get_candidate(candidate_id, workspace_id, sensitivities)
        if candidate is None:
            raise NotFoundError("FAQ 候选不存在")
        return candidate

    def _get_entry(self, principal: Principal, faq_id: uuid.UUID) -> FaqEntry:
        workspace_id, sensitivities = self._scope(principal)
        entry = self.repo.get_entry(faq_id, workspace_id, sensitivities)
        if entry is None:
            raise NotFoundError("FAQ 不存在")
        return entry

    @staticmethod
    def _candidate_item(candidate: FaqCandidate) -> dict[str, Any]:
        return {
            "id": str(candidate.id),
            "representative_question": candidate.representative_question,
            "answer": candidate.answer,
            "sources": list(candidate.sources or []),
            "hit_count": candidate.hit_count,
            "dislike_count": candidate.dislike_count,
            "status": candidate.status,
            "sensitivity": candidate.sensitivity,
            "first_seen_at": candidate.first_seen_at,
            "last_seen_at": candidate.last_seen_at,
        }

    @staticmethod
    def _entry_item(entry: FaqEntry) -> dict[str, Any]:
        return {
            "id": str(entry.id),
            "question": entry.question,
            "answer": entry.answer,
            "sources": list(entry.sources or []),
            "status": entry.status,
            "version": entry.version,
            "sensitivity": entry.sensitivity,
            "stale_reason": entry.stale_reason,
            "published_at": entry.published_at,
            "updated_at": entry.updated_at,
        }

    @staticmethod
    def _alias_item(alias: FaqAlias) -> dict[str, Any]:
        return {
            "id": str(alias.id),
            "question": alias.normalized_question,
            "normalized_question": alias.normalized_question,
            "question_hash": alias.question_hash,
            "has_vector": alias.question_vec is not None,
            "created_at": alias.created_at,
        }

    # ---------------- 候选 ----------------

    def list_candidates(
        self,
        principal: Principal,
        *,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        workspace_id, sensitivities = self._scope(principal)
        rows, total = self.repo.list_candidates(
            workspace_id, sensitivities, status=status, page=page, page_size=page_size
        )
        return [self._candidate_item(row) for row in rows], total

    def get_candidate(self, principal: Principal, candidate_id: uuid.UUID) -> dict[str, Any]:
        return self._candidate_item(self._get_candidate(principal, candidate_id))

    def update_candidate(
        self,
        principal: Principal,
        candidate_id: uuid.UUID,
        *,
        representative_question: str | None = None,
        answer: str | None = None,
        sources: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        candidate = self._get_candidate(principal, candidate_id)
        if candidate.status == FaqCandidateStatus.PUBLISHED.value:
            raise ConflictError("已发布的候选不能修改，请编辑 FAQ 条目")
        if representative_question is not None:
            candidate.representative_question = representative_question
            candidate.representative_hash = question_hash(
                normalize_question(representative_question)
            )
        if answer is not None:
            candidate.answer = answer
        if sources is not None:
            candidate.sources = sources
        self.db.flush()
        return self._candidate_item(candidate)

    def publish_candidate(
        self,
        principal: Principal,
        candidate_id: uuid.UUID,
        *,
        question: str | None = None,
        answer: str | None = None,
        sources: list[dict[str, Any]] | None = None,
        aliases: list[str] | None = None,
        ip: str | None = None,
    ) -> dict[str, Any]:
        candidate = self._get_candidate(principal, candidate_id)
        if candidate.status == FaqCandidateStatus.PUBLISHED.value:
            raise ConflictError("该候选已经发布")

        final_question = (question or candidate.representative_question or "").strip()
        if not final_question:
            raise BadRequestError("FAQ 问法不能为空")
        final_answer = answer if answer is not None else candidate.answer
        final_sources = sources if sources is not None else list(candidate.sources or [])

        normalized = normalize_question(final_question)
        hash_value = question_hash(normalized)
        existing = self.repo.find_alias_by_scope_and_hash(
            principal.user.workspace_id, candidate.sensitivity, hash_value
        )
        if existing is not None:
            raise ConflictError("该问法已存在 FAQ 别名")

        now = datetime.now(UTC)
        entry = FaqEntry(
            workspace_id=principal.user.workspace_id,
            sensitivity=candidate.sensitivity,
            question=final_question,
            answer=final_answer,
            sources=final_sources,
            status=FaqEntryStatus.PUBLISHED.value,
            version=1,
            published_by=principal.user_id,
            published_at=now,
        )
        self.repo.add_entry(entry)
        self.repo.replace_source_documents(entry.id, _document_ids(final_sources))
        self.repo.add_alias(
            FaqAlias(
                faq_id=entry.id,
                workspace_id=entry.workspace_id,
                sensitivity=entry.sensitivity,
                normalized_question=normalized,
                question_hash=hash_value,
                question_vec=candidate.question_vec,
            )
        )
        for alias_question in aliases or []:
            self._add_alias(entry, alias_question)

        candidate.status = FaqCandidateStatus.PUBLISHED.value
        candidate.published_faq_id = entry.id
        self.audit.record(
            AuditAction.FAQ_PUBLISH,
            actor=principal.user,
            workspace_id=entry.workspace_id,
            object_type="faq",
            object_id=entry.id,
            after={"candidate_id": str(candidate.id), "question": final_question[:100]},
            ip=ip,
        )
        self.db.flush()
        self.cache.invalidate(entry.id)
        return self._entry_item(entry)

    def reject_candidate(
        self,
        principal: Principal,
        candidate_id: uuid.UUID,
        *,
        note: str | None = None,
        ip: str | None = None,
    ) -> dict[str, Any]:
        candidate = self._get_candidate(principal, candidate_id)
        candidate.status = FaqCandidateStatus.REJECTED.value
        self.audit.record(
            AuditAction.FAQ_UPDATE,
            actor=principal.user,
            workspace_id=candidate.workspace_id,
            object_type="faq_candidate",
            object_id=candidate.id,
            after={"status": candidate.status, "note": note},
            ip=ip,
        )
        self.db.flush()
        return self._candidate_item(candidate)

    def reopen_candidate(
        self,
        principal: Principal,
        candidate_id: uuid.UUID,
        *,
        note: str | None = None,
        ip: str | None = None,
    ) -> dict[str, Any]:
        candidate = self._get_candidate(principal, candidate_id)
        candidate.status = FaqCandidateStatus.DRAFT.value
        candidate.published_faq_id = None
        self.audit.record(
            AuditAction.FAQ_UPDATE,
            actor=principal.user,
            workspace_id=candidate.workspace_id,
            object_type="faq_candidate",
            object_id=candidate.id,
            after={"status": candidate.status, "note": note},
            ip=ip,
        )
        self.db.flush()
        return self._candidate_item(candidate)

    # ---------------- 已发布条目 ----------------

    def list_entries(
        self,
        principal: Principal,
        *,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        workspace_id, sensitivities = self._scope(principal)
        rows, total = self.repo.list_entries(
            workspace_id, sensitivities, status=status, page=page, page_size=page_size
        )
        return [self._entry_item(row) for row in rows], total

    def get_entry(self, principal: Principal, faq_id: uuid.UUID) -> dict[str, Any]:
        entry = self._get_entry(principal, faq_id)
        detail = self._entry_item(entry)
        detail["aliases"] = [self._alias_item(alias) for alias in self.repo.list_aliases(entry.id)]
        return detail

    def update_entry(
        self,
        principal: Principal,
        faq_id: uuid.UUID,
        *,
        answer: str | None = None,
        sources: list[dict[str, Any]] | None = None,
        ip: str | None = None,
    ) -> dict[str, Any]:
        entry = self._get_entry(principal, faq_id)
        if answer is not None:
            entry.answer = answer
        if sources is not None:
            entry.sources = sources
            self.repo.replace_source_documents(entry.id, _document_ids(sources))
        entry.version += 1
        entry.stale_reason = None
        self.audit.record(
            AuditAction.FAQ_UPDATE,
            actor=principal.user,
            workspace_id=entry.workspace_id,
            object_type="faq",
            object_id=entry.id,
            after={"version": entry.version},
            ip=ip,
        )
        self.db.flush()
        self.cache.invalidate(entry.id)
        return self._entry_item(entry)

    def offline_entry(
        self, principal: Principal, faq_id: uuid.UUID, *, ip: str | None = None
    ) -> dict[str, Any]:
        entry = self._get_entry(principal, faq_id)
        entry.status = FaqEntryStatus.OFFLINE.value
        self.audit.record(
            AuditAction.FAQ_OFFLINE,
            actor=principal.user,
            workspace_id=entry.workspace_id,
            object_type="faq",
            object_id=entry.id,
            after={"status": entry.status},
            ip=ip,
        )
        self.db.flush()
        self.cache.invalidate(entry.id)
        return self._entry_item(entry)

    def republish_entry(
        self, principal: Principal, faq_id: uuid.UUID, *, ip: str | None = None
    ) -> dict[str, Any]:
        entry = self._get_entry(principal, faq_id)
        if entry.status == FaqEntryStatus.PUBLISHED.value and not entry.stale_reason:
            raise ConflictError("该 FAQ 已处于有效发布状态")
        entry.status = FaqEntryStatus.PUBLISHED.value
        entry.stale_reason = None
        entry.version += 1
        self.audit.record(
            AuditAction.FAQ_PUBLISH,
            actor=principal.user,
            workspace_id=entry.workspace_id,
            object_type="faq",
            object_id=entry.id,
            after={"republished": True, "version": entry.version},
            ip=ip,
        )
        self.db.flush()
        self.cache.invalidate(entry.id)
        return self._entry_item(entry)

    def _add_alias(self, entry: FaqEntry, question: str) -> FaqAlias:
        normalized = normalize_question(question)
        if not normalized:
            raise BadRequestError("FAQ 别名不能为空")
        hash_value = question_hash(normalized)
        existing = self.repo.find_alias_by_scope_and_hash(
            entry.workspace_id, entry.sensitivity, hash_value
        )
        if existing is not None:
            raise ConflictError("该问法已存在 FAQ 别名")

        vector: list[float] | None = None
        if provider.is_embedding_configured():
            try:
                vector = provider.embed_texts([question])[0]
            except provider.EmbeddingError:
                vector = None
        return self.repo.add_alias(
            FaqAlias(
                faq_id=entry.id,
                workspace_id=entry.workspace_id,
                sensitivity=entry.sensitivity,
                normalized_question=normalized,
                question_hash=hash_value,
                question_vec=vector,
            )
        )

    def add_alias(
        self,
        principal: Principal,
        faq_id: uuid.UUID,
        question: str,
        *,
        ip: str | None = None,
    ) -> dict[str, Any]:
        entry = self._get_entry(principal, faq_id)
        self._add_alias(entry, question)
        self.audit.record(
            AuditAction.FAQ_UPDATE,
            actor=principal.user,
            workspace_id=entry.workspace_id,
            object_type="faq",
            object_id=entry.id,
            after={"alias_added": question[:100]},
            ip=ip,
        )
        self.db.flush()
        self.cache.invalidate(entry.id)
        return self.get_entry(principal, faq_id)

    def delete_alias(
        self,
        principal: Principal,
        faq_id: uuid.UUID,
        alias_id: uuid.UUID,
        *,
        ip: str | None = None,
    ) -> dict[str, Any]:
        entry = self._get_entry(principal, faq_id)
        _, sensitivities = self._scope(principal)
        alias = self.repo.get_alias(alias_id, principal.user.workspace_id)
        if alias is None or alias.faq_id != faq_id or alias.sensitivity not in sensitivities:
            raise NotFoundError("FAQ 别名不存在")
        self.repo.delete_alias(alias)
        self.audit.record(
            AuditAction.FAQ_UPDATE,
            actor=principal.user,
            workspace_id=entry.workspace_id,
            object_type="faq",
            object_id=entry.id,
            after={"alias_removed": alias.question_hash},
            ip=ip,
        )
        self.db.flush()
        self.cache.invalidate(entry.id)
        return self.get_entry(principal, faq_id)

    def list_hit_logs(
        self,
        principal: Principal,
        faq_id: uuid.UUID,
        *,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        self._get_entry(principal, faq_id)
        workspace_id, sensitivities = self._scope(principal)
        rows, total = self.repo.list_hit_logs(
            faq_id, workspace_id, sensitivities, page=page, page_size=page_size
        )
        return [
            {
                "id": str(row.id),
                "faq_id": str(row.faq_id),
                "match_type": row.match_type,
                "question": row.question,
                "user_id": str(row.user_id) if row.user_id else None,
                "created_at": row.created_at,
            }
            for row in rows
        ], total

    def resolve_hit(
        self, principal: Principal, question: str
    ) -> tuple[FaqEntry | None, FaqMatchType | None, list[float] | None]:
        """按精确优先、语义兜底的顺序解析 FAQ 命中。

        返回的向量可供 RAG 复用；只有语义匹配阶段才需要 embed。
        """
        if not settings.faq_enabled:
            return None, None, None

        normalized = normalize_question(question)
        if not normalized:
            return None, None, None

        workspace_id, sensitivities = self._scope(principal)
        key_sensitivity = highest_sensitivity(sensitivities)
        value_hash = question_hash(normalized)

        exact_key = self.cache.exact_key(workspace_id, key_sensitivity, value_hash)
        cached = self.cache.get(exact_key)
        if cached and cached.get("faq_id"):
            try:
                entry = self.repo.get_published_entry(
                    uuid.UUID(str(cached["faq_id"])), workspace_id, sensitivities
                )
            except ValueError:
                entry = None
            if entry is not None:
                return entry, FaqMatchType.EXACT, None

        alias = self.repo.find_exact_alias(workspace_id, sensitivities, value_hash)
        if alias is not None:
            entry = self.repo.get_published_entry(alias.faq_id, workspace_id, sensitivities)
            if entry is not None:
                self.cache.set(exact_key, entry.id, self._entry_item(entry))
                return entry, FaqMatchType.EXACT, None

        vector: list[float] | None = None
        if provider.is_embedding_configured():
            try:
                vector = provider.embed_texts([question])[0]
            except provider.EmbeddingError:
                vector = None

        if vector is None:
            return None, None, None

        semantic_key = self.cache.semantic_key(workspace_id, key_sensitivity, value_hash)
        cached = self.cache.get(semantic_key)
        if cached and cached.get("faq_id"):
            try:
                entry = self.repo.get_published_entry(
                    uuid.UUID(str(cached["faq_id"])), workspace_id, sensitivities
                )
            except ValueError:
                entry = None
            if entry is not None:
                return entry, FaqMatchType.SEMANTIC, vector

        distance = 1.0 - settings.faq_match_similarity
        alias = self.repo.find_nearest_alias(workspace_id, sensitivities, vector, distance)
        if alias is not None:
            entry = self.repo.get_published_entry(alias.faq_id, workspace_id, sensitivities)
            if entry is not None:
                self.cache.set(semantic_key, entry.id, self._entry_item(entry))
                return entry, FaqMatchType.SEMANTIC, vector

        return None, None, vector

    def record_hit(
        self,
        principal: Principal,
        entry: FaqEntry,
        *,
        match_type: FaqMatchType,
        question: str,
        ip: str | None = None,
    ) -> FaqHitLog:
        log = self.repo.add_hit_log(
            FaqHitLog(
                faq_id=entry.id,
                workspace_id=entry.workspace_id,
                user_id=principal.user_id,
                match_type=match_type.value,
                question=question,
            )
        )
        self.audit.record(
            AuditAction.FAQ_HIT,
            actor=principal.user,
            workspace_id=entry.workspace_id,
            object_type="faq",
            object_id=entry.id,
            after={"match_type": match_type.value, "question": question[:100]},
            ip=ip,
        )
        return log
