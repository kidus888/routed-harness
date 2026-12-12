import csv
import json
from pathlib import Path

import pytest

from scripts.analysis.collect import collect_runs, graded_jobs, price_tokens

PRICES = {
    "reference": {"model": "anthropic/claude-sonnet-5-5"},
    "models": {
        "anthropic/claude-sonnet-5-5": {"input": 2, "output": 10, "cacheRead": 0.1, "cacheWrite": 2.5},
        "nvidia/poolside/laguna-xs-2.1": {"input": 0.06, "output": 0.12, "cacheRead": 0.03, "cacheWrite": 0.06},
        "nvidia/nvidia/nemotron-3-ultra-550b-a55b": {"input": 0.3, "output": 1.2, "cacheRead": 0.06, "cacheWrite": 0.3},
    },
}
TASK_TEXT = "Fix the bug in auth/login.py"


def _usage(decision_id, model, stop="toolUse", inp=1000, cached=0, out=100):
    provider, _, model_id = model.partition("/")
    return {"schema": "route-usage/1", "ts": "2026-12-11T10:00:01Z", "decisionId": decision_id, "kind": "call",
            "provider": provider, "model": model_id, "stopReason": stop,
            "usage": {"input": inp, "output": out, "cacheRead": cached, "cacheWrite": 0}, "latencyMs": 900}


def _decision(n, switched=False):
    return {"schema": "route-decision/1", "decisionId": f"t#a#{n}", "level": "call", "decideMs": 1,
            "engine": {"name": "rules", "input": {"features": {"taskText": TASK_TEXT}},
                       "output": {"tier": "small"}},
            "policy": {"rulesFired": [], "floorsApplied": [], "switched": switched},
            "estimate": {"stayUsd": 0.001, "switchUsd": 0.002}}


def make_trial(runs: Path, config="D", job="tuning-D-01", reward=1.0, models=None, pi_lines=None):
    trial = runs / config / job / "task-x__abc"
    router = trial / "agent" / "router"
    router.mkdir(parents=True)
    (trial / "result.json").write_text(json.dumps({
        "task_name": "swe-rebench/task-x", "verifier_result": {"rewards": {"reward": reward}},
        "exception_info": None, "started_at": "2026-12-11T10:00:00Z", "finished_at": "2026-12-11T10:10:00Z",
        "agent_execution": {"started_at": "2026-12-11T10:00:10Z", "finished_at": "2026-12-11T10:08:10Z"}}))
    models = models or ["nvidia/poolside/laguna-xs-2.1", "nvidia/nvidia/nemotron-3-ultra-550b-a55b"]
    (router / "decisions.jsonl").write_text("".join(json.dumps(_decision(i + 1, switched=i == 1)) + "\n"
                                                    for i in range(len(models))))
    (router / "usage.jsonl").write_text("".join(json.dumps(_usage(f"t#a#{i + 1}", m, cached=500 * i)) + "\n"
                                                for i, m in enumerate(models)))
    (router / "loaded.json").write_text(json.dumps({"pluginVersion": "0.2.1", "policyVersion": "1.2.0",
                                                    "mode": "auto", "engine": "rules"}))
    lines = pi_lines if pi_lines is not None else [
        {"type": "message_end", "message": {"role": "assistant", "stopReason": "toolUse", "durationMs": 1500 + i}}
        for i in range(len(models))]
    (trial / "agent" / "pi.txt").write_text("".join(json.dumps(x) + "\n" for x in lines))
    return trial


def _run(tmp_path):
    prices = tmp_path / "prices.json"
    prices.write_text(json.dumps(PRICES))
    rows, calls = collect_runs(tmp_path / "runs", prices, tmp_path / "results", tmp_path / "traces", repo=tmp_path)
    return rows, calls


def test_price_tokens_splits_parts():
    p = price_tokens("nvidia/nvidia/nemotron-3-ultra-550b-a55b",
                     {"input": 1_000_000, "cacheRead": 1_000_000, "cacheWrite": 0, "output": 1_000_000},
                     PRICES["models"])
    assert p == {"cachedInput": 0.06, "uncachedInput": 0.3, "cacheWrite": 0.0, "output": 1.2}


def test_collect_raises_on_unpriced_model(tmp_path):
    make_trial(tmp_path / "runs", models=["openai/gpt-x"])
    with pytest.raises(ValueError, match="openai/gpt-x"):
        _run(tmp_path)


def test_join_attaches_usage_and_outcome_to_each_decision(tmp_path):
    make_trial(tmp_path / "runs", reward=1.0)
    _run(tmp_path)
    lines = [json.loads(l) for l in (tmp_path / "traces/D/tuning/task-x__abc.jsonl").read_text().splitlines()]
    assert len(lines) == 2
    for i, t in enumerate(lines, start=1):
        assert t["decision"]["decisionId"] == f"t#a#{i}"
        assert [u["decisionId"] for u in t["usage"]] == [f"t#a#{i}"]
        assert t["outcome"] == {"passed": True, "reward": 1.0, "valid": True, "invalidReason": None}
        assert t["source"] == {"file": "runs/D/tuning-D-01/task-x__abc/agent/router/decisions.jsonl", "line": i}
        assert t["decision"]["engine"]["input"]["features"]["taskText"]["chars"] == len(TASK_TEXT)


def test_trial_row_costs_switches_and_paid(tmp_path):
    make_trial(tmp_path / "runs")
    rows, calls = _run(tmp_path)
    (row,) = rows
    assert row["passed"] is True and row["switches"] == 1 and row["calls"] == 2
    assert row["usd_paid"] == 0  # NVIDIA is a free provider
    laguna = 1000 * 0.06 / 1e6 + 100 * 0.12 / 1e6
    ultra = 1000 * 0.3 / 1e6 + 500 * 0.06 / 1e6 + 100 * 1.2 / 1e6
    assert row["usd_published"] == pytest.approx(laguna + ultra, abs=1e-6)
    assert row["cache_hit_rate"] == pytest.approx(500 / 2500, abs=1e-4)
    assert row["agent_s"] == 480.0
    assert [c["pi_duration_ms"] for c in calls] == [1500, 1501]
    with (tmp_path / "results/trials.csv").open() as f:
        assert next(csv.DictReader(f))["task_id"] == "task-x"


def test_failed_reward_is_not_a_pass(tmp_path):
    make_trial(tmp_path / "runs", reward=0.0)
    (row,), _ = _run(tmp_path)
    assert row["valid"] is True and row["passed"] is False


def test_graded_jobs_skip_smoke_and_unlabelled(tmp_path):
    runs = tmp_path / "runs"
    for d in ("A/tuning-A-01", "A/heldout-A-02", "A/smoke-A-2026-12-11", "D/injection-D-01", "smoke/x/tuning-D-01",
              "D/tuning-A-01"):
        (runs / d).mkdir(parents=True)
    assert [(c, s, j.name) for c, s, j in graded_jobs(runs)] == [
        ("A", "heldout", "heldout-A-02"), ("A", "tuning", "tuning-A-01"), ("D", "injection", "injection-D-01")]


def test_pi_durations_left_blank_when_counts_differ(tmp_path):
    make_trial(tmp_path / "runs", pi_lines=[])
    _, calls = _run(tmp_path)
    assert all(c["pi_duration_ms"] == "" for c in calls)


def test_mini_swe_usages_split_cached_tokens_and_time_each_reply(tmp_path):
    import json
    from scripts.analysis.collect import mini_swe_usages
    t = tmp_path / "trial"
    (t / "agent").mkdir(parents=True)
    usage = {"prompt_tokens": 1000, "completion_tokens": 50, "prompt_tokens_details": {"cached_tokens": 800}}
    traj = {"info": {"exit_status": "Submitted", "config": {"model": {"model_name": "openai/nvidia/big"}}},
            "messages": [{"role": "system", "content": "s", "extra": {"timestamp": 100.0}},
                         {"role": "user", "content": "task", "extra": {"timestamp": 101.0}},
                         {"role": "assistant", "content": "a", "extra": {"timestamp": 104.5,
                                                                         "response": {"usage": usage}}},
                         {"role": "user", "content": "obs", "extra": {"timestamp": 105.0}},
                         {"role": "assistant", "content": "b", "extra": {"timestamp": 107.0,
                                                                         "response": {"usage": usage}}}]}
    (t / "agent" / "mini-swe-agent.trajectory.json").write_text(json.dumps(traj))
    (t / "agent" / "mini-swe-agent.txt").write_text("Retrying x as it raised RateLimitError\n" * 3)
    usages, durations, retried = mini_swe_usages(t)
    assert [u["usage"] for u in usages] == [{"input": 200, "cacheRead": 800, "cacheWrite": 0, "output": 50}] * 2
    assert usages[0]["model"] == "nvidia/big" and usages[0]["provider"] == "nvidia"
    assert durations == {0: 3500, 1: 2000} and retried == 3
