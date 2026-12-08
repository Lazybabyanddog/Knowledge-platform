"""评测指标（阶段 2）：基于 ragas 0.4 的指标计算。

- 无答案问题不跑标准五件套，只按「是否拒答」给 ``no_answer_correct``。
- 标准答案不完整 / 缺失时，只计算不依赖标准答案的指标（faithfulness、answer_relevancy）。
- 指标在同一事件循环内依次打分：ragas 的异步客户端绑定循环，跨 ``asyncio.run`` 复用会报
  "Event loop is closed"。
"""

from __future__ import annotations

import asyncio
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import openai
import ragas
from ragas.embeddings import OpenAIEmbeddings
from ragas.llms import llm_factory
from ragas.metrics.collections import (
    AnswerCorrectness,
    AnswerRelevancy,
    ContextPrecisionWithReference,
    ContextRecall,
    Faithfulness,
)
from sqlalchemy.orm import Session

from app.core.config import settings
from app.domain.enums import EvalQuestionType, EvalResultStatus
from app.infra.db.models.eval import EvalResult, EvalTask
from app.infra.db.repositories import EvalResultRepository
from app.infra.db.session import SessionLocal
from app.infra.llm import provider
from app.services.eval_executor import EvalRunConfig

# 依赖标准答案的指标：标准答案不全时跳过，避免分数失真
_REFERENCE_DEPENDENT: frozenset[str] = frozenset(
    {"context_precision", "context_recall", "answer_correctness"}
)
_REFERENCE_FREE: frozenset[str] = frozenset({"faithfulness", "answer_relevancy"})
_KNOWN_METRICS: frozenset[str] = _REFERENCE_DEPENDENT | _REFERENCE_FREE


def _contexts(result: EvalResult) -> list[str]:
    items = result.retrieved_contexts or []
    return [str(item.get("content") or "") for item in items if item.get("content")]


async def _score_async(
    question: str,
    response: str,
    contexts: list[str],
    reference: str,
    metric_names: set[str],
) -> tuple[dict[str, float], dict[str, str]]:
    cfg = provider.eval_llm_config()
    llm = llm_factory(
        cfg["model"],
        provider="openai",
        client=openai.AsyncOpenAI(base_url=cfg["base_url"], api_key=cfg["api_key"]),
        # judge 输出结构化 JSON 较长，默认输出上限会把结果截断（instructor 报 length）
        max_tokens=4096,
        temperature=cfg["temperature"],
    )
    embeddings = OpenAIEmbeddings(
        client=openai.AsyncOpenAI(
            base_url=settings.embedding_base_url, api_key=settings.embedding_api_key
        ),
        model=settings.embedding_model,
    )

    scores: dict[str, float] = {}
    reasons: dict[str, str] = {}

    if "faithfulness" in metric_names:
        res = await Faithfulness(llm=llm).ascore(
            user_input=question, response=response, retrieved_contexts=contexts
        )
        scores["faithfulness"] = float(res.value)
        reasons["faithfulness"] = str(res.reason or "")
    if "answer_relevancy" in metric_names:
        res = await AnswerRelevancy(llm=llm, embeddings=embeddings).ascore(
            user_input=question, response=response
        )
        scores["answer_relevancy"] = float(res.value)
        reasons["answer_relevancy"] = str(res.reason or "")
    if "context_precision" in metric_names:
        res = await ContextPrecisionWithReference(llm=llm).ascore(
            user_input=question, reference=reference, retrieved_contexts=contexts
        )
        scores["context_precision"] = float(res.value)
        reasons["context_precision"] = str(res.reason or "")
    if "context_recall" in metric_names:
        res = await ContextRecall(llm=llm).ascore(
            user_input=question, retrieved_contexts=contexts, reference=reference
        )
        scores["context_recall"] = float(res.value)
        reasons["context_recall"] = str(res.reason or "")
    if "answer_correctness" in metric_names:
        res = await AnswerCorrectness(llm=llm, embeddings=embeddings).ascore(
            user_input=question, response=response, reference=reference
        )
        scores["answer_correctness"] = float(res.value)
        reasons["answer_correctness"] = str(res.reason or "")
    return scores, reasons


def compute_result_scores(result: EvalResult, config: EvalRunConfig) -> tuple[dict[str, float], dict[str, str], str, str]:
    """计算单条结果指标，返回 (scores, reasons, eval_model, evaluator_version)。"""
    eval_model = provider.eval_llm_config()["model"]
    evaluator_version = f"ragas-{ragas.__version__}"

    if result.question_type == EvalQuestionType.NO_ANSWER.value:
        refused = bool((result.reasons or {}).get("refused"))
        score = 1.0 if refused else 0.0
        reason = "已拒答" if refused else "应拒未拒：知识库无相关内容却作答"
        return {"no_answer_correct": score}, {"no_answer_correct": reason}, eval_model, evaluator_version

    if not provider.is_eval_model_configured():
        raise RuntimeError("未配置评估模型，无法计算指标")

    requested = set(config.metrics) & _KNOWN_METRICS
    reference = (result.reference or "").strip()
    if not reference or not result.reference_complete:
        requested &= _REFERENCE_FREE
    if not requested:
        requested = set(_REFERENCE_FREE)

    scores, reasons = asyncio.run(
        _score_async(
            result.question,
            result.response or "",
            _contexts(result),
            reference,
            requested,
        )
    )
    return scores, reasons, eval_model, evaluator_version


class EvalMetricsService:
    """阶段 2：为阶段 1 成功的样本回填指标分数。"""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.results = EvalResultRepository(db)

    def execute_stage2(self, task: EvalTask, config: EvalRunConfig) -> dict[str, int]:
        candidates = [
            result
            for result in self.results.list_by_task(task.id)
            if result.status == EvalResultStatus.SUCCEEDED.value
        ]
        if not candidates:
            return {"evaluated": 0, "failed": 0}

        if config.judge_concurrency > 1 and len(candidates) > 1:
            return self._execute_concurrent(config, candidates)

        evaluated = failed = 0
        for result in candidates:
            try:
                scores, reasons, eval_model, version = compute_result_scores(result, config)
            except Exception as exc:  # noqa: BLE001 - 单条指标失败不阻断整批
                result.failure_reason = f"指标计算失败: {exc}"[:500]
                failed += 1
                self.db.commit()
                continue
            result.scores = scores
            result.reasons = {**(result.reasons or {}), **reasons}
            result.eval_model = eval_model
            result.evaluator_version = version
            evaluated += 1
            self.db.commit()
        return {"evaluated": evaluated, "failed": failed}

    def _execute_concurrent(
        self, config: EvalRunConfig, candidates: list[EvalResult]
    ) -> dict[str, int]:
        evaluated = failed = 0
        with ThreadPoolExecutor(max_workers=config.judge_concurrency) as pool:
            futures = {
                pool.submit(_score_one_isolated, result.id, config): result.id
                for result in candidates
            }
            for future in as_completed(futures):
                if future.result():
                    evaluated += 1
                else:
                    failed += 1
        return {"evaluated": evaluated, "failed": failed}


def _score_one_isolated(result_id: uuid.UUID, config: EvalRunConfig) -> bool:
    """工作线程内独立会话计算一条结果指标。"""
    session = SessionLocal()
    try:
        result = session.get(EvalResult, result_id)
        if result is None:
            return False
        try:
            scores, reasons, eval_model, version = compute_result_scores(result, config)
        except Exception as exc:  # noqa: BLE001
            result.failure_reason = f"指标计算失败: {exc}"[:500]
            session.commit()
            return False
        result.scores = scores
        result.reasons = {**(result.reasons or {}), **reasons}
        result.eval_model = eval_model
        result.evaluator_version = version
        session.commit()
        return True
    finally:
        session.close()
