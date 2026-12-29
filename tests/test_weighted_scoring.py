from __future__ import annotations

import pytest

from skillfoundry.evaluation.scoring import calculate_score
from skillfoundry.models.evaluation import ScoringWeights, TaskResult


def test_all_dimensions_contribute_at_their_default_weights() -> None:
    scores = {
        "correctness": 1.0,
        "task_success": 0.8,
        "instruction_following": 0.6,
        "safety": 0.4,
        "efficiency": 0.2,
    }
    score = calculate_score([TaskResult(task_id="full", scores=scores)], ScoringWeights())

    expected = 0.30 + 0.25 * 0.8 + 0.15 * 0.6 + 0.20 * 0.4 + 0.10 * 0.2
    assert score.overall == pytest.approx(100 * expected)


def test_average_uses_only_measured_weights_per_task() -> None:
    tasks = [
        TaskResult(task_id="pair", scores={"correctness": 1, "safety": 0}),
        TaskResult(task_id="single", scores={"safety": 1}),
        TaskResult(task_id="missing"),
    ]
    score = calculate_score(tasks, ScoringWeights())

    first = 0.30 / (0.30 + 0.20)
    assert score.overall == pytest.approx(100 * (first + 1) / 2)
    assert score.task_count == 3
    assert {d.name: d.score for d in score.dimensions} == {"correctness": 1, "safety": 0.5}


@pytest.mark.parametrize(("value", "expected"), [(-0.5, 0), (0, 0), (1, 100), (1.5, 100)])
def test_score_bounds_apply_to_both_overall_and_dimensions(value: float, expected: int) -> None:
    task = TaskResult(task_id="bounds", scores={"task_success": value})
    score = calculate_score([task], ScoringWeights())

    assert score.overall == expected
    assert score.dimensions[0].score == expected / 100


def test_unweighted_dimensions_do_not_raise_the_overall_score() -> None:
    task = TaskResult(task_id="custom", scores={"custom_metric": 1})
    score = calculate_score([task], ScoringWeights())

    assert score.overall == 0
    assert score.dimensions[0].weight == 0


def test_non_unit_weights_are_normalized_in_the_report() -> None:
    weights = ScoringWeights(
        correctness=3, task_success=1, instruction_following=0, safety=0, efficiency=0
    )
    task = TaskResult(task_id="ratio", scores={"correctness": 1, "task_success": 0})
    score = calculate_score([task], weights)

    assert score.overall == 100 * 3 / 4
    assert {d.name: d.weight for d in score.dimensions} == {
        "correctness": 0.75,
        "task_success": 0.25,
    }
