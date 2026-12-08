"""评测统计聚合与回归对比。

任务完成时把结果聚合成快照写进 ``eval_task.stats``（不做实时聚合）：
前端读快照秒开，历史结果也不会被后续数据集编辑污染。
"""

from __future__ import annotations

from statistics import mean
from typing import Any

from app.domain.enums import EvalResultStatus, EvalReviewStatus
from app.infra.db.models.eval import EvalResult


def _avg(values: list[float]) -> float | None:
    return round(mean(values), 4) if values else None


def _group_average(results: list[EvalResult], key: str) -> dict[str, Any]:
    buckets: dict[str, list[EvalResult]] = {}
    for result in results:
        buckets.setdefault(getattr(result, key), []).append(result)
    grouped: dict[str, Any] = {}
    for group, items in buckets.items():
        metric_values: dict[str, list[float]] = {}
        for item in items:
            for metric, value in (item.scores or {}).items():
                metric_values.setdefault(metric, []).append(float(value))
        grouped[group] = {
            "count": len(items),
            "metrics": {metric: _avg(vals) for metric, vals in metric_values.items()},
        }
    return grouped


def aggregate_results(results: list[EvalResult], *, threshold: float) -> dict[str, Any]:
    """按任务内全部结果聚合统计快照。"""
    executed = sum(1 for r in results if r.status == EvalResultStatus.SUCCEEDED.value)
    failed = sum(1 for r in results if r.status == EvalResultStatus.FAILED.value)
    evaluated = [r for r in results if r.scores]

    metric_values: dict[str, list[float]] = {}
    for result in evaluated:
        for metric, value in (result.scores or {}).items():
            metric_values.setdefault(metric, []).append(float(value))

    low_score = sum(
        1
        for result in evaluated
        if isinstance((result.scores or {}).get("faithfulness"), (int, float))
        and float(result.scores["faithfulness"]) < threshold
    )
    need_review = sum(
        1
        for result in results
        if result.review_status in (EvalReviewStatus.PENDING.value, EvalReviewStatus.IN_REVIEW.value)
    )

    return {
        "samples_total": len(results),
        "executed": executed,
        "failed": failed,
        "evaluated": len(evaluated),
        "need_review": need_review,
        "low_score_count": low_score,
        "metric_avg": {metric: _avg(vals) for metric, vals in metric_values.items()},
        "by_question_type": _group_average(evaluated, "question_type"),
        "by_risk_level": _group_average(evaluated, "risk_level"),
    }


def _index_by_key(results: list[EvalResult]) -> dict[str, EvalResult]:
    indexed: dict[str, EvalResult] = {}
    for result in results:
        key = str(result.sample_id) if result.sample_id else result.question
        indexed[key] = result
    return indexed


def compare_tasks(base: list[EvalResult], candidate: list[EvalResult]) -> dict[str, Any]:
    """两任务回归对比：指标差异 + 分数上升/下降样本清单。"""
    base_index = _index_by_key(base)
    cand_index = _index_by_key(candidate)
    shared_keys = set(base_index) & set(cand_index)

    metrics: set[str] = set()
    for key in shared_keys:
        metrics.update((base_index[key].scores or {}).keys())
        metrics.update((cand_index[key].scores or {}).keys())

    metric_diffs: dict[str, dict[str, float | None]] = {}
    for metric in sorted(metrics):
        base_vals = [
            float(base_index[k].scores[metric])
            for k in shared_keys
            if isinstance((base_index[k].scores or {}).get(metric), (int, float))
        ]
        cand_vals = [
            float(cand_index[k].scores[metric])
            for k in shared_keys
            if isinstance((cand_index[k].scores or {}).get(metric), (int, float))
        ]
        base_avg = _avg(base_vals)
        cand_avg = _avg(cand_vals)
        metric_diffs[metric] = {
            "base": base_avg,
            "candidate": cand_avg,
            "diff": round(cand_avg - base_avg, 4)
            if base_avg is not None and cand_avg is not None
            else None,
        }

    improved: list[dict[str, Any]] = []
    regressed: list[dict[str, Any]] = []
    for key in shared_keys:
        base_scores = base_index[key].scores or {}
        cand_scores = cand_index[key].scores or {}
        common = set(base_scores) & set(cand_scores)
        if not common:
            continue
        delta = _avg(
            [
                float(cand_scores[m]) - float(base_scores[m])
                for m in common
                if isinstance(base_scores[m], (int, float)) and isinstance(cand_scores[m], (int, float))
            ]
        )
        if delta is None:
            continue
        entry = {
            "question": base_index[key].question,
            "base_score": round(_avg([float(base_scores[m]) for m in common if isinstance(base_scores[m], (int, float))]) or 0.0, 4),
            "candidate_score": round(_avg([float(cand_scores[m]) for m in common if isinstance(cand_scores[m], (int, float))]) or 0.0, 4),
            "delta": round(delta, 4),
        }
        if delta > 0.05:
            improved.append(entry)
        elif delta < -0.05:
            regressed.append(entry)

    improved.sort(key=lambda item: item["delta"], reverse=True)
    regressed.sort(key=lambda item: item["delta"])
    return {"metric_diffs": metric_diffs, "improved": improved, "regressed": regressed}
