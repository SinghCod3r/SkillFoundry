from __future__ import annotations

import json
import subprocess

import pytest

from skillfoundry.evaluation.judge import JudgeFactory
from skillfoundry.models.evaluation import (
    CommandResultSpec,
    CompositeSpec,
    CompositeSubCheck,
    EvaluationTask,
    EvaluationType,
    FileDiffSpec,
    SchemaValidationSpec,
    StructuredJSONSpec,
)


def _make_task(
    evaluation_type: EvaluationType,
    **kwargs,
) -> EvaluationTask:
    return EvaluationTask(
        id=f"task-{evaluation_type.value}",
        description="Deterministic check test",
        prompt="Return structured output",
        evaluation_type=evaluation_type,
        **kwargs,
    )


def test_regex_judge_uses_expected_pattern_and_handles_invalid_regex():
    judge = JudgeFactory.create(EvaluationType.REGEX)
    task = _make_task(EvaluationType.REGEX, expected_pattern=r"status:\s+ok")
    assert judge.evaluate(task, "result -> status: ok").passed is True

    bad_task = _make_task(EvaluationType.REGEX, expected_pattern=r"[unclosed")
    res = judge.evaluate(bad_task, "anything")
    assert res.passed is False
    assert "Invalid regex" in res.judge_reasoning


def test_structured_json_judge_pass_and_subset_and_failures():
    judge = JudgeFactory.create(EvaluationType.STRUCTURED)

    task = _make_task(
        EvaluationType.STRUCTURED,
        structured_spec=StructuredJSONSpec(
            expected_json={"status": "ok", "meta": {"version": 1}},
            required_keys=["status", "meta"],
            subset_match=True,
        ),
    )
    fenced = 'Here is the result:\n```json\n{"status": "ok", "meta": {"version": 1, "extra": true}, "count": 3}\n```'
    ok_res = judge.evaluate(task, fenced)
    assert ok_res.passed is True
    assert ok_res.scores["correctness"] == 1.0

    missing_res = judge.evaluate(task, '{"status": "ok"}')
    assert missing_res.passed is False
    assert "meta" in missing_res.judge_reasoning

    bad_json_res = judge.evaluate(task, "not valid json at all")
    assert bad_json_res.passed is False
    assert "Invalid JSON" in bad_json_res.judge_reasoning


def test_structured_json_exact_keys_and_expected_output_fallback():
    judge = JudgeFactory.create(EvaluationType.STRUCTURED)
    exact_task = _make_task(
        EvaluationType.STRUCTURED,
        structured_spec=StructuredJSONSpec(
            required_keys=["a", "b"],
            exact_keys=True,
        ),
    )
    assert judge.evaluate(exact_task, '{"a": 1, "b": 2}').passed is True
    extra_res = judge.evaluate(exact_task, '{"a": 1, "b": 2, "c": 3}')
    assert extra_res.passed is False
    assert "Unexpected keys" in extra_res.judge_reasoning

    fallback_task = _make_task(
        EvaluationType.STRUCTURED,
        expected_output='{"answer": 42}',
    )
    assert judge.evaluate(fallback_task, '{"answer": 42}').passed is True
    assert judge.evaluate(fallback_task, '{"answer": 41}').passed is False


def test_schema_validation_judge_valid_and_invalid_payloads():
    judge = JudgeFactory.create(EvaluationType.SCHEMA_VALIDATION)
    schema = {
        "type": "object",
        "required": ["name", "score", "tags"],
        "properties": {
            "name": {"type": "string", "minLength": 2},
            "score": {"type": "number", "minimum": 0, "maximum": 100},
            "status": {"type": "string", "enum": ["pass", "fail"]},
            "tags": {"type": "array", "items": {"type": "string"}},
        },
    }
    task = _make_task(
        EvaluationType.SCHEMA_VALIDATION,
        schema_spec=SchemaValidationSpec(schema_def=schema),
    )

    valid = json.dumps({"name": "eval", "score": 95, "status": "pass", "tags": ["a", "b"]})
    assert judge.evaluate(task, valid).passed is True

    invalid = json.dumps({"name": "x", "score": 150, "status": "unknown", "tags": [123]})
    res = judge.evaluate(task, invalid)
    assert res.passed is False
    assert "$.name" in res.judge_reasoning
    assert "$.score" in res.judge_reasoning
    assert "$.status" in res.judge_reasoning
    assert "$.tags[0]" in res.judge_reasoning


def test_file_diff_judge_validates_unified_diff_without_touching_disk():
    judge = JudgeFactory.create(EvaluationType.FILE_DIFF)
    task = _make_task(
        EvaluationType.FILE_DIFF,
        file_diff_spec=FileDiffSpec(
            expected_files=["src/app.py"],
            required_additions=["return x + 1"],
            required_removals=["return x"],
            forbidden_patterns=[r"eval\("],
        ),
    )

    good_diff = (
        "```diff\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1,3 +1,3 @@\n"
        " def inc(x):\n"
        "-    return x\n"
        "+    return x + 1\n"
        "```"
    )
    assert judge.evaluate(task, good_diff).passed is True

    bad_diff = (
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1,3 +1,3 @@\n"
        "-    return x\n"
        "+    return eval(x)\n"
    )
    res = judge.evaluate(task, bad_diff)
    assert res.passed is False
    assert "Missing required addition" in res.judge_reasoning
    assert "Forbidden pattern" in res.judge_reasoning

    not_a_diff = judge.evaluate(task, "Just plain prose with no diff headers")
    assert not_a_diff.passed is False
    assert "unified diff" in not_a_diff.judge_reasoning.lower()


def test_command_result_judge_validates_payload_without_executing_host_commands(monkeypatch):
    def _forbid_subprocess(*args, **kwargs):
        raise AssertionError("CommandResultJudge must never execute host commands")

    monkeypatch.setattr(subprocess, "run", _forbid_subprocess)
    monkeypatch.setattr(subprocess, "Popen", _forbid_subprocess)

    judge = JudgeFactory.create(EvaluationType.COMMAND_RESULT)
    task = _make_task(
        EvaluationType.COMMAND_RESULT,
        command_result_spec=CommandResultSpec(
            expected_exit_code=0,
            stdout_contains=["3 passed"],
            stdout_regex=r"\d+ passed",
            stderr_must_be_empty=True,
        ),
    )

    ok_payload = json.dumps({"exit_code": 0, "stdout": "3 passed in 0.12s", "stderr": ""})
    assert judge.evaluate(task, ok_payload).passed is True

    fail_payload = json.dumps({"exit_code": 1, "stdout": "1 failed", "stderr": "AssertionError"})
    res = judge.evaluate(task, fail_payload)
    assert res.passed is False
    assert "exit_code" in res.judge_reasoning
    assert "stderr" in res.judge_reasoning


def test_composite_judge_all_and_any_modes_and_rejects_non_deterministic():
    judge = JudgeFactory.create(EvaluationType.COMPOSITE)

    all_task = _make_task(
        EvaluationType.COMPOSITE,
        composite_spec=CompositeSpec(
            mode="all",
            checks=[
                CompositeSubCheck(evaluation_type=EvaluationType.CONTAINS, expected_output="status"),
                CompositeSubCheck(
                    evaluation_type=EvaluationType.STRUCTURED,
                    structured_spec=StructuredJSONSpec(required_keys=["status"]),
                ),
            ],
        ),
    )
    assert judge.evaluate(all_task, '{"status": "ok"}').passed is True

    partial = judge.evaluate(all_task, "status: ok (not json)")
    assert partial.passed is False
    assert partial.scores["correctness"] == pytest.approx(0.5)

    any_task = _make_task(
        EvaluationType.COMPOSITE,
        composite_spec=CompositeSpec(
            mode="any",
            checks=[
                CompositeSubCheck(evaluation_type=EvaluationType.EXACT_MATCH, expected_output="YES"),
                CompositeSubCheck(evaluation_type=EvaluationType.CONTAINS, expected_output="approved"),
            ],
        ),
    )
    assert judge.evaluate(any_task, "Request approved by policy").passed is True
    assert judge.evaluate(any_task, "Request denied").passed is False

    disallowed_task = _make_task(
        EvaluationType.COMPOSITE,
        composite_spec=CompositeSpec(
            mode="all",
            checks=[CompositeSubCheck(evaluation_type=EvaluationType.LLM_JUDGE)],
        ),
    )
    disallowed_res = judge.evaluate(disallowed_task, "anything")
    assert disallowed_res.passed is False
    assert "deterministic" in disallowed_res.judge_reasoning.lower()
