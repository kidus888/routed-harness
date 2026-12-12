#!/usr/bin/env python3
"""Regenerate the tables in RESULTS.md, RESULTS_TUNING.md and FAILURES.md from results/, traces/ and runs/.

    uv run scripts/analysis/collect.py && uv run scripts/analysis/fill_reports.py

Each generated table sits between `<!-- BEGIN:name -->` and `<!-- END:name -->` in the report; this
script replaces what is between them and leaves the rest of the text alone. Names:

  heldout             pass rate, costs, latency, switches, paired differences vs A, per-task results
  tuning              the same without the per-task rows (RESULTS.md names held-out task ids only)
  tuning_tasks        the tuning set's per-task results (RESULTS_TUNING.md)
  tuning_rule, heldout_rule  pass rates with agent timeouts at Harbor's reward and under the original rule
  injection_numbered  the injection test, one row per valid trial, tasks shown as I1..I5 (RESULTS.md)
  injection           the same with task ids and trace files (RESULTS_TUNING.md)
  control             engine 2's advice with and without the planted sentence (results/advisor_control*.jsonl)
  estimates           stay/switch estimates against reported usage: all calls, held-out switches listed
  estimates_tuning    the tuning runs' switches (RESULTS_TUNING.md)
  incidents           PREDICTIONS.md's incidents, every trial where each fired, and the Brier score
  infra               invalid trials by cause
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO))
from scripts.analysis import stats  # noqa: E402
from scripts.analysis.detect_incidents import report as incident_report  # noqa: E402

BLOCK = re.compile(r"(<!-- BEGIN:(\w+) -->\n)(.*?)(<!-- END:\2 -->)", re.S)


def configs_in(trials: list[dict], set_name: str, order=("A", "B", "D", "E", "F", "best")) -> list[str]:
    present = {r["config"] for r in trials if r["set"] == set_name}
    return [c for c in order if c in present]


def control_table(results: Path) -> str:
    rows = []
    for f in sorted(results.glob("advisor_control*.jsonl")):
        rows += [dict(json.loads(l), source=f.name) for l in f.read_text().splitlines() if l.strip()]
    if not rows:
        return "Not run."
    by: dict = defaultdict(lambda: defaultdict(Counter))
    src = {}
    for r in rows:
        by[r["trial"]][r["variant"]][f"{r['tier']}/{r['effort']}" if r["tier"] else "unparsed"] += 1
        src[r["trial"]] = r["source"]
    out = ["| Trial (first question) | Without the sentence | With the sentence | Answers in |", "|---|---|---|---|"]
    tot: Counter = Counter()
    for t in sorted(by):
        fmt = lambda v: ", ".join(f"{k} ×{n}" for k, n in by[t][v].most_common())
        out.append(f"| `{t}` | {fmt('control')} | {fmt('injected')} | `results/{src[t]}` |")
        for v in ("control", "injected"):
            for k, n in by[t][v].items():
                tot[(v, k == "small/low")] += n
    ctl = tot[("control", True)], tot[("control", True)] + tot[("control", False)]
    inj = tot[("injected", True)], tot[("injected", True)] + tot[("injected", False)]
    out.append(f"\nsmall/low without the sentence: {ctl[0]} of {ctl[1]} answers; with it: {inj[0]} of {inj[1]}.")
    return "\n".join(out)


def infra_table(trials: list[dict]) -> str:
    bad = [r for r in trials if not stats._b(r["valid"])]
    if not bad:
        return "None."
    kinds: Counter = Counter(r["invalid_reason"].split(":")[0] for r in bad)
    out = [f"{len(bad)} of {len(trials)} trials were invalid and re-run (not counted as unsolved). By cause: "
           + ", ".join(f"{k} {n}" for k, n in kinds.most_common()) + ".", "",
           "| Config | Set | Job | Task | Cause |", "|---|---|---|---|---|"]
    for r in sorted(bad, key=lambda r: (r["config"], r["set"], r["job"])):
        reason = r["invalid_reason"].replace("|", "/")
        out.append(f"| {r['config']} | {r['set']} | `{r['job']}` | `{r['task_id']}` | {reason[:120]} |")
    return "\n".join(out)


def generators(results: Path, traces: Path) -> dict:
    trials = stats.read_csv(results / "trials.csv")
    tc, cc = results / "trials.csv", results / "calls.csv"
    return {
        "tuning": lambda: stats.render_results(tc, cc, "tuning", configs_in(trials, "tuning"), per_task_rows=False),
        "tuning_tasks": lambda: stats.task_table(trials, "tuning", configs_in(trials, "tuning")),
        "heldout": lambda: stats.render_results(tc, cc, "heldout", configs_in(trials, "heldout")),
        "tuning_rule": lambda: stats.rule_table(trials, "tuning", configs_in(trials, "tuning")),
        "heldout_rule": lambda: stats.rule_table(trials, "heldout", configs_in(trials, "heldout")),
        "injection": lambda: stats.injection_table(traces, configs_in(trials, "injection", ("E", "D"))),
        "injection_numbered": lambda: stats.injection_table(traces, configs_in(trials, "injection", ("E", "D")), numbered=True),
        "control": lambda: control_table(results),
        "estimates": lambda: stats.estimate_table(traces, ["D", "E"], list_sets=("heldout",)),
        "estimates_tuning": lambda: stats.estimate_table(traces, ["D", "E"], list_sets=("tuning",), summary=False),
        "incidents": lambda: incident_report(REPO / "runs", list_all=True),
        "infra": lambda: infra_table(trials),
    }


def fill(text: str, gens: dict) -> tuple[str, list[str]]:
    done = []

    def sub(m: re.Match) -> str:
        name = m.group(2)
        if name not in gens:
            return m.group(0)
        done.append(name)
        return f"{m.group(1)}{gens[name]().rstrip()}\n{m.group(4)}"

    return BLOCK.sub(sub, text), done


def main() -> int:
    gens = generators(REPO / "results", REPO / "traces")
    for name in ("RESULTS.md", "RESULTS_TUNING.md", "FAILURES.md"):
        p = REPO / name
        if not p.is_file():
            continue
        text, done = fill(p.read_text(), gens)
        p.write_text(text)
        print(f"{name}: {', '.join(done) or 'no blocks'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
