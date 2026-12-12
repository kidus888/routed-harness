#!/usr/bin/env python3
"""The figures DESIGN.md and CLAIMS.md quote from the decision traces of the routed runs (D and E,
tuning and held-out), recomputed from traces/.

    uv run scripts/analysis/trace_numbers.py
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO))
from scripts.analysis import stats  # noqa: E402


def records(traces: Path, configs=("D", "E"), sets=("tuning", "heldout")):
    for c in configs:
        for s in sets:
            for f in sorted((traces / c / s).glob("*.jsonl")):
                for line in f.read_text().splitlines():
                    if line.strip():
                        yield c, s, json.loads(line)


def main() -> int:
    traces = REPO / "traces"
    rows = stats.estimate_rows(traces, ["D", "E"])
    errs = [abs(r["rel_err"]) for r in rows]
    off = [r for r in rows if abs(r["rel_err"]) > 0.3]
    print(f"estimates compared: {len(rows)}; median {100 * stats.percentile(errs, 50):.0f}%, "
          f"p90 {100 * stats.percentile(errs, 90):.0f}%, max {100 * max(errs):.0f}%")
    print(f"off by more than 30%: {len(off)}; cost more than estimated: {sum(r['rel_err'] < 0 for r in off)}; "
          f"cost less: {sum(r['rel_err'] > 0 for r in off)}")
    sw_reply = [r for r in rows if r["switched"]]
    print(f"switches with a reply: {len(sw_reply)}; error range {100 * min(r['rel_err'] for r in sw_reply):+.0f}% "
          f"to {100 * max(r['rel_err'] for r in sw_reply):+.0f}%")

    ups, downs, rules, same_id, refused = [], [], Counter(), 0, 0
    per_set: Counter = Counter()
    for c, s, t in records(traces):
        d = t["decision"]
        if d.get("level", "call") != "call":
            continue
        rules.update(d["policy"]["rulesFired"])
        if not d["policy"]["switched"]:
            continue
        per_set[(c, s)] += 1
        final, prev = d["policy"]["final"], d["policy"]["previous"]
        (ups if final["tier"] == "large" and prev["tier"] == "small" else downs).append(d)
        models = {u.get("model") for u in t["usage"] if u.get("kind") == "call"}
        if models and models == {final["modelId"]}:
            same_id += 1
        refused += any(u.get("stopReason") == "error" for u in t["usage"])
    print(f"switches: {len(ups) + len(downs)} ({len(ups)} up, {len(downs)} down); by config and set: {dict(per_set)}")
    print(f"switches whose usage records all name the new model: {same_id}; with a refused request: {refused}")
    ratio = lambda d: d["estimate"]["switchUsd"] / d["estimate"]["stayUsd"]
    for label, warm in (("cold", False), ("warm", True)):
        xs = sorted(ratio(d) for d in ups if d["estimate"]["cacheNext"]["warm"] is warm and d["estimate"]["stayUsd"])
        if xs:
            print(f"moves up, large cache {label}: {len(xs)}; switch/stay {xs[0]:.1f} to {xs[-1]:.1f}, median {stats.percentile(xs, 50):.1f}")
    pb = [d["estimate"]["paybackCalls"] for d in downs if d["estimate"]["paybackCalls"] is not None]
    cheaper = sum(d["estimate"]["switchUsd"] <= d["estimate"]["stayUsd"] for d in downs)
    cold = sum(not d["estimate"]["cacheCurrent"]["warm"] for d in downs)
    print(f"moves down: {len(downs)}; switch estimate <= stay estimate on {cheaper}; payback calls max {max(pb, default=0):.1f}; "
          f"current cache already cold on {cold}")
    tb = [d["contextLoss"]["thinkingBlocksDropped"] for d in downs]
    print(f"thinking blocks dropped: moves down {min(tb, default=0)} to {max(tb, default=0)} each, {sum(tb)} in all; "
          f"moves up {sum(d['contextLoss']['thinkingBlocksDropped'] for d in ups)}")
    print("rules fired:", dict(rules.most_common()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
