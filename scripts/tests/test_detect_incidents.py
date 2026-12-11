import json
from pathlib import Path

import pytest

from scripts.analysis.detect_incidents import (brier_score, detect_incidents, s1_rate_limited, s2_cold_subtask,
                                               s3_infra_error)


def test_brier():
    assert brier_score({"I1": .8, "I2": .2}, {"I1": 1, "I2": 0}) == pytest.approx(0.04)


def _err(msg):
    return {"role": "assistant", "stopReason": "error", "errorMessage": msg}


OK = {"role": "assistant", "stopReason": "toolUse"}


def test_s1_fires_on_a_recovered_429_but_not_on_other_errors():
    assert s1_rate_limited([OK, _err('429 {"status":429,"title":"Too Many Requests"}'), OK])
    assert not s1_rate_limited([OK, _err("502 Bad Gateway"), OK])


def test_s3_needs_the_last_call_to_fail():
    assert s3_infra_error([OK, _err("429 Too Many Requests")])
    assert not s3_infra_error([_err("429 Too Many Requests"), OK])
    assert not s3_infra_error([OK, {"role": "assistant", "stopReason": "aborted"}])  # the turn cap


def _sub(ts, inp, cached):
    return {"ts": ts, "kind": "subtask", "decisionId": "s1",
            "usage": {"input": inp, "cacheRead": cached, "cacheWrite": 0, "output": 10}}


def test_s2_cold_second_subtask_call():
    assert s2_cold_subtask({"s1": [_sub("2026-12-11T10:00:00Z", 5000, 0), _sub("2026-12-11T10:00:20Z", 5000, 0)]})
    assert not s2_cold_subtask({"s1": [_sub("2026-12-11T10:00:00Z", 5000, 0), _sub("2026-12-11T10:00:20Z", 100, 4900)]})
    # an idle gap over the cache lifetime excuses a cold call
    assert not s2_cold_subtask({"s1": [_sub("2026-12-11T10:00:00Z", 5000, 0), _sub("2026-12-11T10:10:00Z", 5000, 0)]})


def _trial(runs: Path, job: str, msgs: list[dict]) -> None:
    config = job.split("-")[1]
    t = runs / config / job / "task__x"
    (t / "agent" / "router").mkdir(parents=True)
    (t / "result.json").write_text(json.dumps({"finished_at": "2026-12-11T10:00:00Z", "agent_result": {"cost_usd": None}}))
    (t / "agent" / "pi.txt").write_text("".join(json.dumps({"type": "message_end", "message": m}) + "\n" for m in msgs))


def test_only_tuning_and_heldout_runs_count(tmp_path):
    runs = tmp_path / "runs"
    rl = [OK, _err("429 Too Many Requests")]
    _trial(runs, "injection-E-01", rl)
    _trial(runs, "tuning-D-01", [OK])
    fired, checked = detect_incidents(runs)
    assert checked["trials"] == 1 and fired["S1"] == [] and fired["S3"] == []
    _trial(runs, "heldout-A-01", rl)
    fired, _ = detect_incidents(runs)
    assert fired["S1"] == ["runs/A/heldout-A-01/task__x"] and fired["S3"] == ["runs/A/heldout-A-01/task__x"]
