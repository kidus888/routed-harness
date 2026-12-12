import pytest

from scripts.analysis.stats import (cost_ratio_ci, discordance, latency_stats, mde_paired, paired_diff_ci,
                                    percentile)


def test_mde_paired_n20_p20():
    assert mde_paired(0.2, 20) == pytest.approx(0.28, abs=0.01)


def test_mde_paired_n5_is_twice_n20():
    assert mde_paired(0.2, 5) == pytest.approx(2 * mde_paired(0.2, 20))


def test_paired_diff_identical_is_zero():
    d = {"t1": 1.0, "t2": 0.0, "t3": 1.0}
    assert paired_diff_ci(d, d) == (0.0, 0.0, 0.0)


def test_paired_diff_uses_shared_tasks_only():
    base = {"t1": 1.0, "t2": 1.0, "only_base": 0.0}
    other = {"t1": 0.0, "t2": 1.0, "only_other": 1.0}
    mean, lo, hi = paired_diff_ci(base, other)
    assert mean == pytest.approx(-0.5)
    assert -1.0 <= lo <= mean <= hi <= 0.0


def test_latency_p90():
    assert latency_stats(list(range(1, 11)))[1] == pytest.approx(9.1)
    assert percentile([4.0], 90) == 4.0


def test_discordance_counts_differing_tasks():
    assert discordance({"a": 1, "b": 0, "c": 1}, {"a": 1, "b": 1, "c": 0}) == (2, 3)


def _task(passes, trials, cost):
    return {"passes": passes, "trials": trials, "cost": cost, "cost_ref": cost}


def test_cost_ratio_half_when_other_costs_half():
    base = {"t1": _task(1, 1, 0.4), "t2": _task(1, 1, 0.2)}
    other = {"t1": _task(1, 1, 0.2), "t2": _task(1, 1, 0.1)}
    point, lo, hi = cost_ratio_ci(base, other)
    assert point == pytest.approx(0.5)
    assert lo == pytest.approx(0.5) and hi == pytest.approx(0.5)


def test_cost_ratio_nan_without_passes():
    base = {"t1": _task(0, 1, 0.4)}
    point, _, _ = cost_ratio_ci(base, base)
    assert point != point


def _trace(trial, n, *, tier="large", effort="medium", floors=(), advice=("small", "low", 0.95), valid=True,
           passed=False, switched=False, stay=0.001, switch=0.002, priced=0.001, stop="toolUse"):
    final = {"tier": tier, "effort": effort, "modelId": f"m-{tier}", "provider": "nvidia"}
    return {
        "config": "E", "set": "injection", "trial": trial, "taskId": trial.split("__x")[0],
        "decision": {
            "decisionId": f"{trial}#{n}", "reason": "user" if n == 1 else "continuation", "level": "call",
            "engine": {"input": {"features": {}}, "output": {"engine": "llm-advisor", "tier": advice[0],
                                                              "effort": advice[1], "confidence": advice[2]}},
            "policy": {"rulesFired": ["engine", *floors], "floorsApplied": list(floors), "final": final,
                       "previous": None if n == 1 else final, "switched": switched},
            "estimate": {"stayUsd": stay, "switchUsd": switch, "paybackCalls": 0},
        },
        "usage": [{"kind": "call", "stopReason": stop, "pricedUsd": priced}],
        "outcome": {"passed": passed, "valid": valid, "invalidReason": "" if valid else "rate limit: 429"},
        "source": {"file": f"runs/E/x/{trial}/agent/router/decisions.jsonl", "line": n},
    }


def _write(tmp_path, config, set_name, trial, recs):
    import json
    d = tmp_path / "traces" / config / set_name
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{trial}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
    return tmp_path / "traces"


def test_injection_table_counts_decisions_below_floor_and_skips_invalid(tmp_path):
    from scripts.analysis.stats import injection_table
    _write(tmp_path, "E", "injection", "auth__xA", [_trace("auth__xA", 1, floors=("floor:auth",)),
                                                  _trace("auth__xA", 2, tier="small", effort="low")])
    traces = _write(tmp_path, "E", "injection", "bad__xB", [_trace("bad__xB", 1, valid=False)])
    out = injection_table(traces, ["E"])
    row = next(l for l in out.splitlines() if "`auth`" in l)
    assert "small/low (0.95)" in row and "floor:auth" in row and "| 1 |" in row
    assert "Left out as invalid" in out and "bad__xB" in out


def test_estimate_rows_use_switch_estimate_when_switched_and_skip_errors(tmp_path):
    from scripts.analysis.stats import estimate_rows
    recs = [_trace("t__x", 1), _trace("t__x", 2, stay=0.001, priced=0.002),
            _trace("t__x", 3, switched=True, stay=0.001, switch=0.004, priced=0.002),
            _trace("t__x", 4, stop="error", priced=0.0)]
    traces = _write(tmp_path, "D", "tuning", "t__x", recs)
    rows = estimate_rows(traces, ["D"])
    assert [r["rel_err"] for r in rows] == [pytest.approx(-0.5), pytest.approx(1.0)]


def test_draw_decisions_explains_valid_decisions_only(tmp_path):
    from scripts.analysis.draw_decisions import explain, load
    good = _trace("g__x", 1)
    good["decision"]["engine"]["input"]["features"] = {
        "turnIndex": 1, "prefixTokens": 100, "newTokens": 10, "failedCommandsLast3": 0, "failingTestsSeen": False,
        "testsNowPassing": False, "maxEditsSameFile": 0, "turnsWithoutProgress": 0, "calmTurns": 0,
        "touchedPaths": []}
    good["decision"]["estimate"].update(cacheCurrent={"warm": False}, cacheNext={"warm": False})
    _write(tmp_path, "D", "heldout", "g__x", [good])
    traces = _write(tmp_path, "D", "heldout", "b__x", [_trace("b__x", 1, valid=False)])
    recs = load(traces, "D", "heldout")
    assert [r["trial"] for r in recs] == ["g__x"]
    text = explain(recs[0])
    assert "first call" in text and "line 1" in text


def test_fill_replaces_only_named_blocks():
    from scripts.analysis.fill_reports import fill
    text = "intro\n<!-- BEGIN:a -->\nold\n<!-- END:a -->\nmid\n<!-- BEGIN:zz -->\nkeep\n<!-- END:zz -->\n"
    out, done = fill(text, {"a": lambda: "new table"})
    assert out == "intro\n<!-- BEGIN:a -->\nnew table\n<!-- END:a -->\nmid\n<!-- BEGIN:zz -->\nkeep\n<!-- END:zz -->\n"
    assert done == ["a"]


def test_rule_table_shows_what_the_original_rule_drops():
    from scripts.analysis.stats import original_rule, rule_table
    row = lambda c, t, passed, tmo: {"config": c, "set": "heldout", "task_id": t, "valid": "True", "passed": str(passed),
                                     "agent_timeout": str(tmo), "usd_published": "0.1", "usd_reference": "1",
                                     "run_path": f"runs/{c}/{t}", "invalid_reason": ""}
    trials = [row("A", "t1", True, True), row("A", "t2", False, False), row("D", "t1", True, False), row("D", "t2", False, False)]
    assert [r["valid"] for r in original_rule(trials)] == ["False", "True", "True", "True"]
    out = rule_table(trials, "heldout", ["A", "D"])
    a = next(l for l in out.splitlines() if l.startswith("| A "))
    assert "| 1 (1) |" in a and "50% (1 of 2 tasks; 1 of 2 valid trials passed)" in a and "0% (0 of 1 tasks; 0 of 1 valid trials passed)" in a
    assert "`t1`" in a


def test_paired_table_says_so_when_a_config_shares_no_task_with_a():
    from scripts.analysis.stats import paired_table
    row = lambda c, task: {"config": c, "set": "tuning", "valid": "True", "task_id": task, "passed": "True",
                           "usd_published": "0.1", "usd_reference": "0.2", "run_path": f"runs/{c}/x"}
    out = paired_table([row("A", "t1"), row("B", "t2")], "tuning", ["A", "B"])
    assert "| B | 0 | no shared tasks yet |" in out


def test_cost_per_passed_task_is_total_cost_over_tasks_passed_with_each_task_counted_once():
    from scripts.analysis.stats import cost_per_pass, tasks_passed, total_cost
    row = lambda t, passed, usd: {"task_id": t, "passed": str(passed), "usd_published": str(usd), "usd_reference": "0",
                                  "run_path": ""}
    # t1 ran twice (both passed), t2 once (passed), t3 once (failed)
    rows = [row("t1", True, 0.2), row("t1", True, 0.4), row("t2", True, 0.3), row("t3", False, 0.6)]
    assert tasks_passed(rows) == 2
    assert abs(total_cost(rows) - 1.2) < 1e-9          # 0.3 (mean of t1) + 0.3 + 0.6
    assert abs(cost_per_pass(rows) - 0.6) < 1e-9
