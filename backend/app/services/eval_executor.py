"""评测执行器（阶段 1）：按生产口径逐条执行问答并落执行轨迹。

方向甲：复用 ``RetrievalService.search_with_vector`` + ``build_ask_messages`` + 生成，
得到的答案与 ``/ask``（无 FAQ 短路时）一致。FAQ 缓存会绕过检索、让 RAGAS 的
context 指标失真，因此评测执行器固定跳过 FAQ，直接走「检索 + 生成」。
"""

from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import Principal
from app.domain.enums import EvalResultStatus
from app.infra.db.models import AppUser
from app.infra.db.models.eval import EvalResult, EvalSample, EvalTask
from app.infra.db.repositories import (
    EvalResultRepository,
    EvalSampleRepository,
    UserRepository,
)
from app.infra.db.session import SessionLocal
from app.infra.llm import provider
from app.services.retrieval_service import (
    NO_HIT_ANSWER,
    RetrievalService,
    build_ask_messages,
)

# 拒答判定关键词：与 NO_HIT_ANSWER 及其常见变体保持一致
_REFUSAL_KEYWORDS = (
    "未找到",
    "没有找到",
    "无法回答",
    "资料不足",
    "没有相关信息",
    "未涉及",
    "知识库中没有",
)


def build_principal(db: Session, user_id: uuid.UUID | None) -> Principal:
    """后台任务里重建 Principal：以任务创建者的角色与权限执行，保证检索可见范围一致。"""
    user = db.get(AppUser, user_id) if user_id else None
    if user is None:
        raise RuntimeError("评测任务缺少创建者，无法确定检索范围")
    roles, permissions = UserRepository(db).list_roles_and_permissions(user.id)
    return Principal(user=user, roles=roles, permissions=frozenset(permissions))


def detect_refusal(response: str) -> bool:
    """判定答案是否为拒答：空答案或命中拒答话术。"""
    text = (response or "").strip()
    if not text:
        return True
    if NO_HIT_ANSWER in text:
        return True
    return any(keyword in text for keyword in _REFUSAL_KEYWORDS)


@dataclass(frozen=True, slots=True)
class EvalRunConfig:
    """从任务配置快照解析出的可执行参数。"""

    top_k: int | None
    doc_type: str | None
    generation_model: str | None
    prompt_version: str | None
    eval_model: str | None
    review_threshold: float
    metrics: tuple[str, ...]
    gen_concurrency: int
    judge_concurrency: int

    @classmethod
    def from_snapshot(cls, snapshot: dict[str, Any] | None) -> EvalRunConfig:
        data = snapshot or {}
        return cls(
            top_k=_opt_int(data.get("top_k")),
            doc_type=_opt_str(data.get("doc_type")),
            generation_model=_opt_str(data.get("generation_model")),
            prompt_version=_opt_str(data.get("prompt_version")),
            eval_model=_opt_str(data.get("eval_model")),
            review_threshold=float(
                data.get("review_threshold", settings.eval_review_faithfulness_threshold)
            ),
            metrics=_as_metrics(data.get("metrics")),
            gen_concurrency=max(1, int(data.get("gen_concurrency", settings.eval_gen_concurrency))),
            judge_concurrency=max(
                1, int(data.get("judge_concurrency", settings.eval_judge_concurrency))
            ),
        )


def _opt_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _opt_str(value: Any) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _as_metrics(value: Any) -> tuple[str, ...]:
    default = ("faithfulness", "context_precision", "context_recall", "answer_correctness", "answer_relevancy")
    if not value:
        return default
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value)
    return default


def run_question(
    db: Session,
    principal: Principal,
    question: str,
    *,
    top_k: int | None,
    doc_type: str | None,
    generation_model: str | None,
) -> dict[str, Any]:
    """执行一条问答，返回执行轨迹。检索不到片段时按生产口径返回 ``NO_HIT_ANSWER``。"""
    started = time.monotonic()
    retrieval = RetrievalService(db)
    hits, _vector = retrieval.search_with_vector(
        principal, question, top_k=top_k, doc_type=doc_type
    )
    contexts = [
        {
            "index": index,
            "chunk_id": hit.chunk_id,
            "document_id": hit.document_id,
            "title": hit.title,
            "version_no": hit.version_no,
            "page_no": hit.first_page_no,
            "heading_path": hit.heading_path,
            "score": hit.score,
            "content": hit.content,
        }
        for index, hit in enumerate(hits, start=1)
    ]
    if hits:
        messages = build_ask_messages(question, hits)
        response = provider.chat_text(messages, model=generation_model).strip()
    else:
        response = NO_HIT_ANSWER
    elapsed_ms = int((time.monotonic() - started) * 1000)
    return {
        "retrieved_contexts": contexts,
        "response": response,
        "hit_count": len(hits),
        "elapsed_ms": elapsed_ms,
        "refused": detect_refusal(response),
    }


def apply_trace(result: EvalResult, trace: dict[str, Any]) -> None:
    result.retrieved_contexts = trace["retrieved_contexts"]
    result.response = trace["response"]
    result.hit_count = trace["hit_count"]
    result.elapsed_ms = trace["elapsed_ms"]
    # 无答案样本：阶段 1 即把「是否拒答」记入 reasons，供阶段 2 与复核使用
    result.reasons = {**(result.reasons or {}), "refused": bool(trace.get("refused"))}


def _sample_doc_type(sample: EvalSample, config: EvalRunConfig) -> str | None:
    scope = sample.doc_scope or {}
    return scope.get("doc_type") or config.doc_type


class EvalExecutorService:
    """阶段 1 执行服务；支持顺序与有界并发两种模式。"""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.results = EvalResultRepository(db)

    def ensure_results(self, task: EvalTask) -> list[EvalResult]:
        """为任务内每条活跃样本创建 pending 结果行（幂等，已存在的跳过）。"""
        sample_repo = EvalSampleRepository(self.db)
        existing = {
            result.sample_id for result in self.results.list_by_task(task.id)
        }
        created: list[EvalResult] = []
        for sample in sample_repo.list_active(task.dataset_id) if task.dataset_id else []:
            if sample.id in existing:
                continue
            created.append(
                EvalResult(
                    task_id=task.id,
                    sample_id=sample.id,
                    workspace_id=task.workspace_id,
                    question=sample.question,
                    question_type=sample.question_type,
                    reference=sample.reference,
                    reference_complete=sample.reference_complete,
                    risk_level=sample.risk_level,
                    source="offline",
                    status=EvalResultStatus.PENDING.value,
                )
            )
        if created:
            self.results.add_many(created)
        return created

    def execute_stage1(self, task: EvalTask, config: EvalRunConfig) -> dict[str, int]:
        """执行所有未完成样本；返回本次统计。"""
        pending = [
            result
            for result in self.results.list_by_task(task.id)
            if result.status != EvalResultStatus.SUCCEEDED.value
        ]
        if not pending:
            return {"executed": 0, "failed": 0}

        if config.gen_concurrency > 1 and len(pending) > 1:
            return self._execute_concurrent(task, config, pending)

        executed = failed = 0
        principal = build_principal(self.db, task.created_by)
        for result in pending:
            try:
                trace = run_question(
                    self.db,
                    principal,
                    result.question,
                    top_k=config.top_k,
                    doc_type=config.doc_type,
                    generation_model=config.generation_model,
                )
                apply_trace(result, trace)
                result.status = EvalResultStatus.SUCCEEDED.value
                result.failure_reason = None
                executed += 1
            except Exception as exc:  # noqa: BLE001 - 单条失败不阻断整批
                result.status = EvalResultStatus.FAILED.value
                result.failure_reason = str(exc)[:500]
                failed += 1
            self.db.commit()
        return {"executed": executed, "failed": failed}

    def _execute_concurrent(
        self, task: EvalTask, config: EvalRunConfig, pending: list[EvalResult]
    ) -> dict[str, int]:
        """有界并发：每条样本独立会话执行，生成调用在多个工作线程内并行。"""
        executed = failed = 0
        with ThreadPoolExecutor(max_workers=config.gen_concurrency) as pool:
            futures = {
                pool.submit(
                    _run_one_isolated,
                    result.id,
                    task.created_by,
                    config.top_k,
                    config.doc_type,
                    config.generation_model,
                ): result.id
                for result in pending
            }
            for future in as_completed(futures):
                if future.result():
                    executed += 1
                else:
                    failed += 1
        return {"executed": executed, "failed": failed}


def _run_one_isolated(
    result_id: uuid.UUID,
    created_by: uuid.UUID | None,
    top_k: int | None,
    doc_type: str | None,
    generation_model: str | None,
) -> bool:
    """工作线程内独立会话执行一条样本并回写结果；成功返回 True。"""
    session = SessionLocal()
    try:
        principal = build_principal(session, created_by)
        result = session.get(EvalResult, result_id)
        if result is None:
            return False
        try:
            trace = run_question(
                session,
                principal,
                result.question,
                top_k=top_k,
                doc_type=doc_type,
                generation_model=generation_model,
            )
            apply_trace(result, trace)
            result.status = EvalResultStatus.SUCCEEDED.value
            result.failure_reason = None
            session.commit()
            return True
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            result = session.get(EvalResult, result_id)
            if result is not None:
                result.status = EvalResultStatus.FAILED.value
                result.failure_reason = str(exc)[:500]
                session.commit()
            return False
    finally:
        session.close()
