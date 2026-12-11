#!/usr/bin/env python3
"""Check each incident's "occurred if" line from PREDICTIONS.md against the graded runs, and score the
predictions (Brier 1950).

    uv run scripts/analysis/detect_incidents.py            # a markdown report on stdout

Which runs count (PREDICTIONS.md, "Which runs count"): tuning and held-out trials, in configurations
that load the plugin (A, B, D, E and best). Injection, smoke and F runs do not count. Each criterion is
coded as written:

  S1  an assistant message ended with stopReason "error" and an errorMessage that reports HTTP 429 or a
      rate limit (whether or not Pi's retry then recovered).
  S2  in a routed trial with at least one sub-task: a sub-task's second or later call has a prompt of
      at least 4,096 tokens and cacheRead 0 with no idle gap over ttlS since its previous call; or,
      over a batch with sub-tasks, sub-task calls read under 20% of their prompt from cache while
      the parent calls read over 60%.
  S3  the trial is an infra_error: an assistant message ended with stopReason "error" and no
      successful call followed (the turn cap's stop is "aborted", not "error", so it is excluded).
  S4  for a trial with a non-zero cost, the receipt's usd.total and Harbor's agent_result.cost_usd
      differ by more than 10%. A trial where either reading is missing cannot fire it.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

try:
    from scripts.analysis.collect import graded_jobs, trial_dirs
except ImportError:  # run as a script from scripts/analysis/
    from collect import graded_jobs, trial_dirs

REPO = Path(__file__).resolve().parent.parent.parent
COUNTED_SETS = ("tuning", "heldout")
COUNTED_CONFIGS = ("A", "B", "D", "E", "best")
PREDICTIONS = {"S1": 0.45, "S2": 0.15, "S3": 0.70, "S4": 0.50}
RATE_LIMIT = re.compile(r"\b429\b|rate.?limit|too many requests", re.I)
SUBTASK_TTL_S = 300


def brier_score(preds: dict[str, float], outcomes: dict[str, int]) -> float:
    return sum((preds[k] - outcomes[k]) ** 2 for k in preds) / len(preds)


def assistant_messages(trial: Path) -> list[dict]:
    pi = trial / "agent" / "pi.txt"
    out = []
    if not pi.is_file():
        return out
    for line in pi.read_text(errors="replace").splitlines():
        if '"message_end"' not in line:
            continue
        try:
            m = json.loads(line).get("message") or {}
        except ValueError:
            continue
        if m.get("role") == "assistant":
            out.append(m)
    return out


def s1_rate_limited(msgs: list[dict]) -> bool:
    return any(m.get("stopReason") == "error" and RATE_LIMIT.search(str(m.get("errorMessage", ""))) for m in msgs)


def s3_infra_error(msgs: list[dict]) -> bool:
    return bool(msgs) and msgs[-1].get("stopReason") == "error"


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.is_file() else []


def subtask_calls(trial: Path) -> dict[str, list[dict]]:
    """Sub-task usage records by sub-task decision id, in order."""
    out: dict[str, list[dict]] = defaultdict(list)
    for u in _jsonl(trial / "agent" / "router" / "usage.jsonl"):
        if u.get("kind") == "subtask":
            out[u["decisionId"]].append(u)
    return dict(out)


def _ts(u: dict) -> float:
    from datetime import datetime
    return datetime.fromisoformat(u["ts"].replace("Z", "+00:00")).timestamp()


def s2_cold_subtask(calls: dict[str, list[dict]]) -> bool:
    for seq in calls.values():
        for prev, u in zip(seq, seq[1:]):
            us = u.get("usage") or {}
            prompt = us.get("input", 0) + us.get("cacheRead", 0) + us.get("cacheWrite", 0)
            if prompt >= 4096 and us.get("cacheRead", 0) == 0 and _ts(u) - _ts(prev) <= SUBTASK_TTL_S:
                return True
    return False


def _read_share(usages: list[dict]) -> float | None:
    read = sum((u.get("usage") or {}).get("cacheRead", 0) for u in usages)
    prompt = sum(sum((u.get("usage") or {}).get(k, 0) for k in ("input", "cacheRead", "cacheWrite")) for u in usages)
    return read / prompt if prompt else None


def s4_costs_disagree(trial: Path) -> bool:
    receipt = trial / "agent" / "router" / "receipt.json"
    if not receipt.is_file():
        return False
    mine = (json.loads(receipt.read_text()).get("usd") or {}).get("total")
    harbor = (json.loads((trial / "result.json").read_text()).get("agent_result") or {}).get("cost_usd")
    if not mine or harbor is None:
        return False
    return abs(mine - harbor) / max(abs(mine), abs(harbor)) > 0.10


def detect_incidents(runs_dir: Path) -> tuple[dict[str, list[str]], dict[str, int]]:
    """(incident -> trial folders where its criterion fired, counts of what was checked)."""
    fired: dict[str, list[str]] = {k: [] for k in PREDICTIONS}
    checked = {"trials": 0, "trials_with_subtasks": 0, "trials_with_cost_from_harbor": 0}
    batches: dict[str, list[Path]] = defaultdict(list)
    for config, set_name, job in graded_jobs(runs_dir):
        if set_name not in COUNTED_SETS or config not in COUNTED_CONFIGS:
            continue
        for trial in trial_dirs(job):
            checked["trials"] += 1
            rel = str(trial.relative_to(runs_dir.parent)) if trial.is_relative_to(runs_dir.parent) else str(trial)
            msgs = assistant_messages(trial)
            if s1_rate_limited(msgs):
                fired["S1"].append(rel)
            if s3_infra_error(msgs):
                fired["S3"].append(rel)
            calls = subtask_calls(trial)
            if calls:
                checked["trials_with_subtasks"] += 1
                batches[f"{config}/{set_name}"].append(trial)
                if s2_cold_subtask(calls):
                    fired["S2"].append(rel)
            if (json.loads((trial / "result.json").read_text()).get("agent_result") or {}).get("cost_usd") is not None:
                checked["trials_with_cost_from_harbor"] += 1
            if s4_costs_disagree(trial):
                fired["S4"].append(rel)
    for batch, trials in batches.items():
        sub = [u for t in trials for seq in subtask_calls(t).values() for u in seq]
        parent = [u for t in trials for u in _jsonl(t / "agent" / "router" / "usage.jsonl") if u.get("kind") == "call"]
        s, p = _read_share(sub), _read_share(parent)
        if s is not None and p is not None and s < 0.20 and p > 0.60:
            fired["S2"].append(f"batch {batch}")
    return fired, checked


def report(runs_dir: Path, list_all: bool = False) -> str:
    fired, checked = detect_incidents(runs_dir)
    outcomes = {k: int(bool(v)) for k, v in fired.items()}
    out = [f"Trials checked: {checked['trials']} (tuning and held-out; A, B, D, E, best). "
           f"With sub-tasks: {checked['trials_with_subtasks']}. "
           f"With a cost reported by Harbor: {checked['trials_with_cost_from_harbor']}.", "",
           "| Incident | Predicted | Occurred | Trials where it fired |", "|---|---|---|---|"]
    for k, p in PREDICTIONS.items():
        where = fired[k]
        cut = len(where) if list_all else 6
        shown = ", ".join(f"`{w}`" for w in where[:cut]) + (f" and {len(where) - cut} more" if len(where) > cut else "")
        out.append(f"| {k} | {p:.2f} | {'yes' if outcomes[k] else 'no'} | {len(where)}{': ' + shown if where else ''} |")
    out.append(f"\nBrier score: {brier_score(PREDICTIONS, outcomes):.4f} "
               "(0 is perfect; saying 0.5 for every incident scores 0.25)")
    return "\n".join(out)


def main() -> int:
    import sys
    print(report(REPO / "runs", list_all="--all" in sys.argv[1:]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
