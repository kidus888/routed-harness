#!/usr/bin/env python3
"""Draw decisions at random from the traces and explain each one, the way the interview does.

    uv run scripts/analysis/draw_decisions.py                       # 5 decisions from held-out D
    uv run scripts/analysis/draw_decisions.py --config D --set heldout --n 5 --seed 7

For each decision: the trial and call, why the router was asked, the signals it saw, the engine's
advice, the rules that fired, the model chosen, the stay and switch estimates, what the provider
reported for the call, and how the task ended. Only valid trials are drawn from.
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent


def load(traces: Path, config: str, set_name: str) -> list[dict]:
    recs = []
    for f in sorted((traces / config / set_name).glob("*.jsonl")):
        for line in f.read_text().splitlines():
            t = json.loads(line)
            if t["outcome"]["valid"]:
                recs.append(t)
    return recs


def explain(t: dict) -> str:
    d = t["decision"]
    f = d["engine"]["input"]["features"]
    adv = d["engine"]["output"]
    pol = d["policy"]
    est = d["estimate"]
    prev = pol.get("previous")
    fin = pol["final"]
    lines = [
        f"### {d['decisionId']}  ({t['config']}, {t['set']}; task {'passed' if t['outcome']['passed'] else 'failed'})",
        f"- Record: `{t['source']['file']}` line {t['source']['line']}",
        f"- Asked because: {d['reason']} (turn {d.get('turnIndex', f['turnIndex'])}, level {d.get('level', 'call')})",
        f"- Signals: prefix {f['prefixTokens']:,} tokens (+{f['newTokens']:,} new); failed commands in last 3 turns "
        f"{f['failedCommandsLast3']}; failing tests seen {f['failingTestsSeen']}; tests now passing "
        f"{f['testsNowPassing']}; same-file edits {f['maxEditsSameFile']}; turns without progress "
        f"{f['turnsWithoutProgress']}; calm turns {f['calmTurns']}; files touched {len(f['touchedPaths'])}",
        f"- Engine ({adv.get('engine')}): {adv.get('tier')}/{adv.get('effort')} at confidence "
        f"{adv.get('confidence')}: {adv.get('rationale')}" + (f" [error: {adv['error']}]" if adv.get("error") else ""),
        f"- Rules fired: {', '.join(pol['rulesFired']) or 'none'}; floors: {', '.join(pol.get('floorsApplied', [])) or 'none'}",
        f"- Chosen: {fin['tier']} ({fin['modelId']}, effort {fin['effort']})"
        + (f", switched from {prev['tier']}/{prev['effort']}" if pol["switched"] and prev else
           (", no switch" if prev else ", first call")),
    ]
    if est.get("stayUsd") is not None:
        pb = est.get("paybackCalls")
        lines.append(
            f"- Estimates: stay ${est['stayUsd']:.4f}, switch ${est['switchUsd']:.4f} for the next call "
            f"(cache on current model {'warm' if est['cacheCurrent']['warm'] else 'cold'}, "
            f"{est['cacheCurrent'].get('cachedTokens', 0):,} tokens; on the other "
            f"{'warm' if est['cacheNext']['warm'] else 'cold'}); payback {pb if pb is not None else 'n/a'} calls")
    loss = d.get("contextLoss") or {}
    if loss.get("thinkingBlocksDropped"):
        lines.append(f"- Lost at the switch: {loss['thinkingBlocksDropped']} thinking blocks")
    for u in t["usage"]:
        us = u.get("usage") or {}
        lines.append(
            f"- Provider reported ({u['kind']}, {u.get('model')}, stop {u['stopReason']}): input {us.get('input', 0):,}, "
            f"cache read {us.get('cacheRead', 0):,}, output {us.get('output', 0):,}; priced ${u.get('pricedUsd') or 0:.4f}")
    lines.append(f"- Plugin's own summary: {d.get('summary', '')}")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="D")
    ap.add_argument("--set", default="heldout")
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--seed", type=int)
    ap.add_argument("--traces", type=Path, default=REPO / "traces")
    a = ap.parse_args()
    recs = load(a.traces, a.config, a.set)
    if not recs:
        print(f"No valid decisions in {a.traces / a.config / a.set}")
        return 1
    rng = random.Random(a.seed)
    for t in sorted(rng.sample(recs, min(a.n, len(recs))), key=lambda t: t["source"]["file"]):
        print(explain(t) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
