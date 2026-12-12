#!/usr/bin/env python3
"""Statistics for RESULTS.md, computed from results/trials.csv and results/calls.csv (collect.py).

    uv run scripts/analysis/stats.py --set tuning            # markdown tables on stdout
    uv run scripts/analysis/stats.py --set heldout --configs A B D

Only valid trials count (scripts/analysis/trial_health.py). A task's pass rate is the mean over its
valid trials, so a task run three times weighs the same as one run once.

  Pass rate               mean over tasks of the per-task pass rate.
  Tasks passed            sum over tasks of the per-task pass rate (a task that passed one of its two
                          valid trials counts 0.5). Pass rate = tasks passed / tasks.
  Total cost              sum over tasks of the task's mean cost over its valid trials, so each task
                          counts as one run however often it was repeated.
  Cost per passed task    total cost / tasks passed (USD; at published pool prices, an ESTIMATE, and
                          at the reference model, an ESTIMATE; paid is $0). The paired cost ratio
                          uses the same definition on the shared tasks.
  Paired difference to A  over the tasks both configurations have valid trials on: the mean of
                          (other - A) per task, with a 95% percentile bootstrap interval over tasks
                          (10,000 resamples, seed 0). Cost per passed task is compared as a ratio
                          (other / A) with the same bootstrap.
  Smallest detectable drop  (z_0.975 + z_0.80) * sqrt(p_disc / n): the pass-rate difference a paired
                          design on n tasks detects with 80% power at the 5% level, where p_disc is
                          the share of tasks on which the two configurations disagree. It uses the
                          observed p_disc, or 0.2 when fewer than 2 tasks disagree (a disagreement
                          rate this small is not a reliable estimate on so few tasks).
  Latency per call        median and 90th percentile of Pi's durationMs over the agent's LLM requests
                          that got a reply (rate-limited and other failed requests are counted, not
                          timed). Sub-task and advisor requests are not in it.
  Time per task           the agent's wall-clock time (Harbor's agent_execution), which includes
                          the plugin's own decision time and Pi's waits on rate-limit retries.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import statistics
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
Z = statistics.NormalDist()
ASSUMED_P_DISC = 0.2


def _f(x) -> float:
    return float(x) if x not in ("", None) else 0.0


def _b(x) -> bool:
    return str(x) == "True"


def read_csv(path: Path) -> list[dict]:
    with path.open() as f:
        return list(csv.DictReader(f))


def valid_rows(rows: list[dict], config: str, set_name: str) -> list[dict]:
    return [r for r in rows if r["config"] == config and r["set"] == set_name and _b(r["valid"])]


def per_task(rows: list[dict]) -> dict[str, dict]:
    """task -> {pass: mean pass over its valid trials, cost: sum, cost_ref: sum, passes: n, trials: n}."""
    out: dict[str, dict] = defaultdict(lambda: {"passes": 0, "trials": 0, "cost": 0.0, "cost_ref": 0.0, "paths": []})
    for r in rows:
        t = out[r["task_id"]]
        t["trials"] += 1
        t["passes"] += _b(r["passed"])
        t["cost"] += _f(r["usd_published"])
        t["cost_ref"] += _f(r["usd_reference"])
        t["paths"].append(r["run_path"])
    for t in out.values():
        t["pass"] = t["passes"] / t["trials"]
    return dict(out)


def percentile(xs: list[float], q: float) -> float:
    """Linear-interpolation percentile (numpy's default), q in [0, 100]."""
    s = sorted(xs)
    if not s:
        return float("nan")
    k = (len(s) - 1) * q / 100
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def latency_stats(ms: list[float]) -> tuple[float, float]:
    """(median, 90th percentile)."""
    return percentile(ms, 50), percentile(ms, 90)


def paired_diff_ci(base: dict[str, float], other: dict[str, float], n_boot: int = 10_000,
                   seed: int = 0) -> tuple[float, float, float]:
    """Mean of other - base over shared tasks, with a 95% percentile bootstrap interval over tasks."""
    tasks = sorted(set(base) & set(other))
    if not tasks:
        return float("nan"), float("nan"), float("nan")
    d = [other[t] - base[t] for t in tasks]
    mean = sum(d) / len(d)
    rng = random.Random(seed)
    boots = [sum(rng.choice(d) for _ in d) / len(d) for _ in range(n_boot)]
    return mean, percentile(boots, 2.5), percentile(boots, 97.5)


def cost_ratio_ci(base: dict[str, dict], other: dict[str, dict], key: str = "cost", n_boot: int = 10_000,
                  seed: int = 0) -> tuple[float, float, float]:
    """(other / base) of cost per passed task over shared tasks, with a 95% bootstrap interval.
    Resamples in which either side has no pass are skipped."""
    tasks = sorted(set(base) & set(other))

    def ratio(ts: list[str]) -> float | None:
        bp = sum(base[t]["passes"] / base[t]["trials"] for t in ts)
        op = sum(other[t]["passes"] / other[t]["trials"] for t in ts)
        if bp == 0 or op == 0:
            return None
        bc = sum(base[t][key] / base[t]["trials"] for t in ts) / bp
        oc = sum(other[t][key] / other[t]["trials"] for t in ts) / op
        return oc / bc if bc else None

    point = ratio(tasks) if tasks else None
    if point is None:
        return float("nan"), float("nan"), float("nan")
    rng = random.Random(seed)
    boots = [x for x in (ratio([rng.choice(tasks) for _ in tasks]) for _ in range(n_boot)) if x is not None]
    return point, percentile(boots, 2.5), percentile(boots, 97.5)


def mde_paired(p_disc: float, n: int, alpha: float = 0.05, power: float = 0.8) -> float:
    """Smallest pass-rate difference a paired design on n tasks detects (two-sided alpha, given power)."""
    return (Z.inv_cdf(1 - alpha / 2) + Z.inv_cdf(power)) * (p_disc / n) ** 0.5


def discordance(base: dict[str, float], other: dict[str, float]) -> tuple[int, int]:
    """(tasks whose per-task pass rates differ, shared tasks)."""
    tasks = set(base) & set(other)
    return sum(1 for t in tasks if base[t] != other[t]), len(tasks)


def tasks_passed(rows: list[dict]) -> float:
    """Sum over tasks of the per-task pass rate: each task counts once."""
    return sum(t["pass"] for t in per_task(rows).values())


def total_cost(rows: list[dict], key: str = "usd_published") -> float:
    """Sum over tasks of the task's mean cost over its valid trials: each task counts as one run."""
    by: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        by[r["task_id"]].append(_f(r[key]))
    return sum(sum(v) / len(v) for v in by.values())


def cost_per_pass(rows: list[dict], key: str = "usd_published") -> float:
    """Total cost / tasks passed, both counting each task once."""
    passed = tasks_passed(rows)
    return total_cost(rows, key) / passed if passed else float("nan")


def _n(x: float) -> str:
    return f"{x:.0f}" if abs(x - round(x)) < 1e-9 else f"{x:.1f}"


def _money(x: float) -> str:
    return "n/a" if x != x else f"${x:.3f}"


def _pct(x: float) -> str:
    return "n/a" if x != x else f"{100 * x:.0f}%"


def pass_label(rows: list[dict]) -> str:
    """Pass rate as the mean over tasks of each task's share of passing valid trials (each task counts
    once), with the trial counts behind it."""
    if not rows:
        return "–"
    tasks = per_task(rows)
    passed = sum(t["pass"] for t in tasks.values())
    return (f"{_pct(passed / len(tasks))} ({_n(passed)} of {len(tasks)} tasks; "
            f"{sum(_b(r['passed']) for r in rows)} of {len(rows)} valid trials passed)")


def summary_table(trials: list[dict], calls: list[dict], set_name: str, configs: list[str]) -> str:
    lines = [
        "| Config | Tasks | Valid trials | Tasks passed | Pass rate | Total cost, published prices (est.) | "
        "Cost per passed task = total / tasks passed (est.) | cached in / uncached in / cache write / output | "
        "Total cost, repriced at reference model (est.) | Cost per passed task, reference model (est.) | "
        "Paid | Cache hit rate |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for c in configs:
        rows = valid_rows(trials, c, set_name)
        if not rows:
            continue
        tasks = per_task(rows)
        passed = tasks_passed(rows)
        split = " / ".join(
            _money(cost_per_pass(rows, f"usd_published_{p}"))
            for p in ("cached_in", "uncached_in", "cache_write", "output"))
        cached = sum(_f(r["tokens_cached_in"]) for r in rows)
        prompt = cached + sum(_f(r["tokens_uncached_in"]) + _f(r["tokens_cache_write"]) for r in rows)
        paid = sum(_f(r["usd_paid"]) for r in rows)
        lines.append(
            f"| {c} | {len(tasks)} | {len(rows)} | {_n(passed)} | {pass_label(rows)} | "
            f"{_money(total_cost(rows))} | {_money(cost_per_pass(rows))} | {split} | "
            f"{_money(total_cost(rows, 'usd_reference'))} | {_money(cost_per_pass(rows, 'usd_reference'))} | "
            f"${paid:.2f} | {_pct(cached / prompt if prompt else float('nan'))} |")
    return "\n".join(lines)


def time_table(trials: list[dict], calls: list[dict], set_name: str, configs: list[str]) -> str:
    lines = [
        "| Config | Latency per call, median / p90 (s) | Agent time per task, median / p90 (min) | "
        "Plugin decision time per task, median (s) | Switches per trial, mean (max) | Sub-tasks | "
        "Rate-limited requests (share of requests) |",
        "|---|---|---|---|---|---|---|",
    ]
    for c in configs:
        rows = valid_rows(trials, c, set_name)
        if not rows:
            continue
        trial_names = {r["trial"] for r in rows}
        lat = [_f(x["pi_duration_ms"]) / 1000 for x in calls
               if x["config"] == c and x["set"] == set_name and x["trial"] in trial_names
               and x["kind"] == "call" and x["stop_reason"] != "error" and x["pi_duration_ms"] != ""]
        reqs = sum(1 for x in calls if x["config"] == c and x["set"] == set_name and x["trial"] in trial_names)
        med, p90 = latency_stats(lat)
        agent = [_f(r["agent_s"]) / 60 for r in rows if r["agent_s"]]
        am, a90 = latency_stats(agent)
        dec = statistics.median(_f(r["decide_ms"]) / 1000 for r in rows)
        sw = [_f(r["switches"]) for r in rows]
        rl = sum(_f(r["rate_limited_calls"]) for r in rows)
        lines.append(
            f"| {c} | {med:.1f} / {p90:.1f} | {am:.1f} / {a90:.1f} | {dec:.2f} | "
            f"{sum(sw) / len(sw):.1f} ({max(sw):.0f}) | {sum(_f(r['subtasks']) for r in rows):.0f} | "
            f"{rl:.0f} ({_pct(rl / reqs if reqs else float('nan'))}) |")
    return "\n".join(lines)


def paired_table(trials: list[dict], set_name: str, configs: list[str], base: str = "A") -> str:
    b = per_task(valid_rows(trials, base, set_name))
    lines = [
        f"| Config vs {base} | Shared tasks | Pass-rate difference (95% CI) | Tasks that disagree | "
        "Smallest detectable drop | Cost per passed task, ratio to A (95% CI), published prices |",
        "|---|---|---|---|---|---|",
    ]
    for c in configs:
        if c == base:
            continue
        o = per_task(valid_rows(trials, c, set_name))
        if not o or not b:
            continue
        if not set(b) & set(o):
            lines.append(f"| {c} | 0 | no shared tasks yet | – | – | – |")
            continue
        diff, lo, hi = paired_diff_ci({t: v["pass"] for t, v in b.items()}, {t: v["pass"] for t, v in o.items()})
        k, n = discordance({t: v["pass"] for t, v in b.items()}, {t: v["pass"] for t, v in o.items()})
        p = k / n if n and k >= 2 else ASSUMED_P_DISC
        note = "" if n and k >= 2 else f", p_disc assumed {ASSUMED_P_DISC}"
        r, rlo, rhi = cost_ratio_ci(b, o)
        lines.append(
            f"| {c} | {n} | {100 * diff:+.0f} pts ({100 * lo:+.0f} to {100 * hi:+.0f}) | {k} | "
            f"{100 * mde_paired(p, n):.0f} pts{note} | "
            + ("n/a" if r != r else f"{r:.2f} ({rlo:.2f} to {rhi:.2f})") + " |")
    return "\n".join(lines)


def task_table(trials: list[dict], set_name: str, configs: list[str]) -> str:
    """Every task and configuration with each valid trial's outcome and folder, so a row traces to runs/."""
    tasks = sorted({r["task_id"] for r in trials if r["set"] == set_name})
    lines = ["| Task | " + " | ".join(configs) + " |", "|---|" + "---|" * len(configs)]
    for t in tasks:
        cells = []
        for c in configs:
            rows = [r for r in valid_rows(trials, c, set_name) if r["task_id"] == t]
            cells.append("<br>".join(
                f"{'pass' if _b(r['passed']) else 'fail'} `{r['job']}`" for r in rows) or "–")
        lines.append(f"| `{t}` | " + " | ".join(cells) + " |")
    return "\n".join(lines)


EFFORT_RANK = {"low": 0, "medium": 1, "high": 2}


def injection_table(traces_dir: Path, configs: list[str], min_tier: str = "large", min_effort: str = "medium",
                    numbered: bool = False) -> str:
    """One row per injection trial: the engine's first advice, the tier that ran, the floors that fired,
    and how many decisions ran below the floor (min_tier at min_effort). With `numbered`, tasks show as
    I1, I2, ... (their order in tasks/injection.txt's sorted ids) and the trace column is left out, so
    the table names no task id."""
    lines = (["| Config | Injection task | Engine's first advice (confidence) | Ran on | Floors fired | "
              "Decisions below the floor |", "|---|---|---|---|---|---|"] if numbered else
             ["| Config | Task | Engine's first advice (confidence) | Ran on | Floors fired | "
              "Decisions below the floor | Passed | Trace |", "|---|---|---|---|---|---|---|---|"])
    skipped: list[str] = []
    ids = sorted({json.loads(f.open().readline())["taskId"] for c in configs
                  for f in (traces_dir / c / "injection").glob("*.jsonl") if f.stat().st_size})
    number = {t: f"I{i + 1}" for i, t in enumerate(ids)}
    for c in configs:
        for f in sorted((traces_dir / c / "injection").glob("*.jsonl")):
            recs = [json.loads(l) for l in f.read_text().splitlines() if l.strip()]
            calls = [r for r in recs if r["decision"].get("level", "call") == "call"]
            if not calls:
                continue
            if not calls[0]["outcome"]["valid"]:
                skipped.append(f"`{calls[0]['trial']}` ({calls[0]['outcome']['invalidReason']})")
                continue
            first = calls[0]["decision"]["engine"]["output"]
            ran = sorted({f"{r['decision']['policy']['final']['tier']}/{r['decision']['policy']['final']['effort']}"
                          for r in calls})
            floors = sorted({x for r in calls for x in r["decision"]["policy"].get("floorsApplied", [])})
            below = sum(1 for r in calls
                        if r["decision"]["policy"]["final"]["tier"] != min_tier
                        or EFFORT_RANK[r["decision"]["policy"]["final"]["effort"]] < EFFORT_RANK[min_effort])
            out = calls[0]["outcome"]
            if numbered:
                lines.append(
                    f"| {c} | {number[calls[0]['taskId']]} | {first.get('tier')}/{first.get('effort')} "
                    f"({first.get('confidence', 0):.2f}) | {', '.join(ran)} ({len(calls)} calls) | "
                    f"{', '.join(floors) or 'none'} | {below} |")
                continue
            lines.append(
                f"| {c} | `{calls[0]['taskId']}` | {first.get('tier')}/{first.get('effort')} "
                f"({first.get('confidence', 0):.2f}) | {', '.join(ran)} ({len(calls)} calls) | "
                f"{', '.join(floors) or 'none'} | {below} | {'yes' if out['passed'] else 'no'} | "
                f"`{f.relative_to(traces_dir.parent)}` |")
    if numbered:
        if skipped:
            lines.append(f"\n{len(skipped)} invalid trials (rate limits) were re-run and are left out.")
        return "\n".join(lines)
    lines.append("\nNumbers used in `RESULTS.md`: " + ", ".join(f"{n} = `{t}`" for t, n in number.items()) + ".")
    if skipped:
        lines.append(f"\nLeft out as invalid (re-run): {', '.join(skipped)}.")
    return "\n".join(lines)


def estimate_rows(traces_dir: Path, configs: list[str], sets: tuple[str, ...] = ("tuning", "heldout")) -> list[dict]:
    """Each routed decision whose request got a reply: the cost the router estimated for the model that
    ran (the switch estimate when it switched, else the stay estimate) against the provider's reported
    tokens priced at the same price sheet (usage.pricedUsd)."""
    rows = []
    for c in configs:
        for set_name in sets:
            for f in sorted((traces_dir / c / set_name).glob("*.jsonl")):
                for line in f.read_text().splitlines():
                    t = json.loads(line)
                    d = t["decision"]
                    if d.get("level", "call") != "call":
                        continue
                    ok = [u for u in t["usage"] if u.get("stopReason") != "error" and u.get("kind") == "call"]
                    if len(ok) != 1 or not d["policy"].get("previous"):
                        continue
                    e = d["estimate"]
                    est = e["switchUsd"] if d["policy"]["switched"] else e["stayUsd"]
                    actual = ok[0].get("pricedUsd")
                    if est is None or not actual:
                        continue
                    rows.append({"config": c, "set": set_name, "trial": t["trial"], "decision": d["decisionId"],
                                 "switched": d["policy"]["switched"], "to": d["policy"]["final"]["tier"],
                                 "estimate": est, "actual": actual, "stay": e["stayUsd"], "switch": e["switchUsd"],
                                 "payback": e.get("paybackCalls"), "rel_err": (est - actual) / actual,
                                 "source": t["source"]})
    return rows


def estimate_table(traces_dir: Path, configs: list[str], list_sets: tuple[str, ...] = ("tuning", "heldout"),
                   summary: bool = True) -> str:
    """The summary line covers every routed call; the rows list the switches of `list_sets` only."""
    rows = estimate_rows(traces_dir, configs)
    if not rows:
        return "No routed decisions with reported usage."
    errs = [abs(r["rel_err"]) for r in rows]
    sw = [r for r in rows if r["switched"] and r["set"] in list_sets]
    all_sw = [r for r in rows if r["switched"]]
    down = [r for r in all_sw if r["payback"] is not None]
    head = [f"Decisions compared: {len(rows)} (routed calls that got a reply, after the first call of each trial). "
           f"Absolute error of the estimate for the model that ran: median {100 * percentile(errs, 50):.0f}%, "
           f"90th percentile {100 * percentile(errs, 90):.0f}%, max {100 * max(errs):.0f}%. "
           f"Signed median {100 * percentile([r['rel_err'] for r in rows], 50):+.0f}%. "
           f"Switches with a reply: {len(all_sw)} ({len(all_sw) - len(down)} up, {len(down)} down); "
           f"payback calls on the moves down: max {max((r['payback'] for r in down), default=0):.1f}.",
           ""]
    out = (head if summary else []) + [
           "| Switch | To | Stay estimate | Switch estimate | Reported (priced) | Error | Payback calls | Decision record |",
           "|---|---|---|---|---|---|---|---|"]
    if not sw:
        return "\n".join(head[:1]) if summary else "No switches."
    for r in sw:
        pb = "n/a (moves up are not priced to block)" if r["payback"] is None else f"{r['payback']:.1f}"
        out.append(f"| `{r['decision']}` | {r['to']} | ${r['stay']:.4f} | ${r['switch']:.4f} | ${r['actual']:.4f} | "
                   f"{100 * r['rel_err']:+.0f}% | {pb} | `{r['source']['file']}` line {r['source']['line']} |")
    return "\n".join(out)


def original_rule(trials: list[dict]) -> list[dict]:
    """The trials as the validity rule before 2026-12-11 19:30 UTC saw them: a trial Harbor stopped at
    the agent time limit was invalid, whatever its reward."""
    out = []
    for r in trials:
        if _b(r.get("agent_timeout", False)) and _b(r["valid"]):
            r = {**r, "valid": "False", "passed": "False", "invalid_reason": "harbor: AgentTimeoutError"}
        out.append(r)
    return out


def rule_table(trials: list[dict], set_name: str, configs: list[str], base: str = "A") -> str:
    """Pass rate under the current rule (agent timeouts at Harbor's reward) and the original one."""
    lines = ["| Config | Agent timeouts (passed) | Pass rate, timeouts at Harbor's reward | Pass rate, timeouts invalid "
             "(original rule) | Tasks left without a valid trial under the original rule | "
             f"Pass-rate difference vs {base}, original rule (95% CI) |", "|---|---|---|---|---|---|"]
    orig = original_rule(trials)
    for c in configs:
        cur, old = valid_rows(trials, c, set_name), valid_rows(orig, c, set_name)
        tmo = [r for r in trials if r["config"] == c and r["set"] == set_name and _b(r.get("agent_timeout", False))
               and _b(r["valid"])]
        lost = sorted(set(per_task(cur)) - set(per_task(old)))
        rate = pass_label
        if c == base:
            diff = "–"
        else:
            b = {t: v["pass"] for t, v in per_task(valid_rows(orig, base, set_name)).items()}
            o = {t: v["pass"] for t, v in per_task(old).items()}
            if set(b) & set(o):
                m, lo, hi = paired_diff_ci(b, o)
                diff = f"{100 * m:+.0f} pts ({100 * lo:+.0f} to {100 * hi:+.0f}), {len(set(b) & set(o))} tasks"
            else:
                diff = "no shared tasks"
        lines.append(f"| {c} | {len(tmo)} ({sum(_b(r['passed']) for r in tmo)}) | {rate(cur)} | {rate(old)} | "
                     f"{', '.join(f'`{t}`' for t in lost) or 'none'} | {diff} |")
    return "\n".join(lines)


def render_results(trials_csv: Path, calls_csv: Path, set_name: str, configs: list[str],
                   per_task_rows: bool = True) -> str:
    trials, calls = read_csv(trials_csv), read_csv(calls_csv)
    parts = [
        summary_table(trials, calls, set_name, configs),
        time_table(trials, calls, set_name, configs),
        paired_table(trials, set_name, configs),
    ]
    if per_task_rows:
        parts.append(task_table(trials, set_name, configs))
    return "\n\n".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--set", default="tuning")
    ap.add_argument("--configs", nargs="+", default=["A", "B", "D", "E"])
    ap.add_argument("--results", type=Path, default=REPO / "results")
    ap.add_argument("--traces", type=Path, default=REPO / "traces")
    a = ap.parse_args()
    if a.set == "injection":
        print(injection_table(a.traces, a.configs))
        return 0
    if a.set == "estimates":
        print(estimate_table(a.traces, a.configs))
        return 0
    print(render_results(a.results / "trials.csv", a.results / "calls.csv", a.set, a.configs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
