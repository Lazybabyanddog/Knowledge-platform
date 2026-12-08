"""回归对比纯函数测试：不依赖数据库，只校验差异与升降清单。"""

from __future__ import annotations

from app.infra.db.models.eval import EvalResult
from app.services.eval_stats import compare_tasks


def _result(question: str, **scores: float) -> EvalResult:
    result = EvalResult()
    result.question = question
    result.scores = dict(scores)
    return result


def test_compare_reports_diff_and_changes() -> None:
    base = [
        _result("q1", faithfulness=0.4, answer_relevancy=0.6),
        _result("q2", faithfulness=0.9, answer_relevancy=0.9),
    ]
    candidate = [
        _result("q1", faithfulness=0.9, answer_relevancy=0.9),  # 明显变好
        _result("q2", faithfulness=0.3, answer_relevancy=0.4),  # 明显变差
    ]

    report = compare_tasks(base, candidate)

    assert report["metric_diffs"]["faithfulness"]["base"] == 0.65
    assert report["metric_diffs"]["faithfulness"]["candidate"] == 0.6
    assert report["metric_diffs"]["faithfulness"]["diff"] == -0.05

    improved_questions = {item["question"] for item in report["improved"]}
    regressed_questions = {item["question"] for item in report["regressed"]}
    assert improved_questions == {"q1"}
    assert regressed_questions == {"q2"}
