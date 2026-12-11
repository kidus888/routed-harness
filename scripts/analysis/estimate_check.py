#!/usr/bin/env python3
"""Compare each decision's cost estimate with the cost of the usage the provider reported.

For every decision in <trace>/decisions.jsonl, take the estimate for the model that actually
ran (switchUsd if the decision switched model, else stayUsd) and compare it with pricedUsd of
the linked usage record in <trace>/usage.jsonl (the provider's reported tokens at the prices in
the price sheet). Prints one row per call and a summary.

Usage: estimate_check.py <trace_dir> [--provider-log provider.jsonl]
"""
import argparse
import json
import statistics
from pathlib import Path


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def rows(trace: Path) -> list[dict]:
    decisions = load(trace / "decisions.jsonl")
    usage = {u["decisionId"]: u for u in load(trace / "usage.jsonl") if u.get("decisionId")}
    out = []
    for i, d in enumerate(decisions, 1):
        e, pol = d["estimate"], d["policy"]
        est = e["switchUsd"] if pol["switched"] else e["stayUsd"]
        if not pol.get("previous"):
            est = e["stayUsd"]  # first call: current == next, both cold
        u = usage.get(d["decisionId"])
        actual = u["pricedUsd"] if u else None
        err = (est - actual) / actual if est is not None and actual else None
        f = pol["final"]
        out.append({
            "call": i, "reason": d["reason"], "model": f"{f['provider']}/{f['modelId']}", "effort": f["effort"],
            "rules": ",".join(pol["rulesFired"]), "switched": pol["switched"],
            "cache": "warm" if e["cacheCurrent"]["warm"] else f"cold:{e['cacheCurrent'].get('resetReason')}",
            "estimate": est, "actual": actual, "rel_err": err,
            "reported": None if not u else {k: u["usage"][k] for k in ("input", "cacheRead", "cacheWrite", "output")},
        })
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("trace", type=Path)
    a = ap.parse_args()
    rs = rows(a.trace)
    print(f"{'call':>4} {'reason':12} {'model':24} {'rules':28} {'cache':11} {'estimate$':>10} {'actual$':>10} {'err':>7}  reported in/read/write/out")
    for r in rs:
        rep = r["reported"] or {}
        err = "n/a" if r["rel_err"] is None else f"{r['rel_err']:+.0%}"
        est = "n/a" if r["estimate"] is None else f"{r['estimate']:.6f}"
        act = "n/a" if r["actual"] is None else f"{r['actual']:.6f}"
        print(f"{r['call']:>4} {r['reason']:12} {r['model'] + ':' + r['effort']:24} {r['rules'][:28]:28} {r['cache']:11} {est:>10} {act:>10} {err:>7}  "
              f"{rep.get('input')}/{rep.get('cacheRead')}/{rep.get('cacheWrite')}/{rep.get('output')}")
    errs = [abs(r["rel_err"]) for r in rs if r["rel_err"] is not None]
    sw = [r for r in rs if r["switched"]]
    if errs:
        print(f"\nCalls with an estimate and reported usage: {len(errs)}; median |error| {statistics.median(errs):.0%}; max {max(errs):.0%}")
    for r in sw:
        if r["rel_err"] is None:  # the switched request was refused (e.g. HTTP 429): no tokens to compare
            print(f"Switch at call {r['call']} to {r['model']}: estimate {r['estimate'] or 0:.6f}, no reported usage (request failed)")
        else:
            print(f"Switch at call {r['call']} to {r['model']}: estimate {r['estimate']:.6f} vs actual {r['actual']:.6f} ({r['rel_err']:+.0%})")


if __name__ == "__main__":
    main()
