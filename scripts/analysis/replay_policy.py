#!/usr/bin/env python3
"""Replay finished routed trials under a policy and model the cost of each tier sequence (REPLAY.md).

    uv run scripts/analysis/replay_policy.py --policy replay/policy-failures-3.yaml runs/D/tuning-D-0{1..7}

For each trial it runs the plugin's own replay (plugin/scripts/replay.ts, unchanged since the frozen
tag) on the recorded Pi session and decision records, and reads back the tier each call ran on and
the tier the policy now chooses. It then prices both tier sequences over the same recorded tokens:

  modelled cost   each assistant message's provider-reported tokens at its tier's published price
                  (config/prices.json); its cache-read tokens count as cached only when the call
                  before it ran on the same tier, otherwise as uncached input (a switch starts a cold
                  cache). Output and new input are the recorded ones on either tier.

Both sides use the same model, so the difference isolates the tier choice. It is an estimate: the
agent would have produced other tokens on another model, and a replay cannot tell whether the task
would still pass.

Failed requests (--drop-errors, the default). Pi's session file keeps every assistant message,
including the error replies to requests the provider refused (HTTP 429 on the NVIDIA free API) that
Pi then retried. The live plugin never counted those as turns: a retry keeps its turn number and
stays on the same model. The replay as shipped counts each of them as a turn, so its calm-turn and
no-progress counts run ahead of the live ones (REPLAY.md, fidelity check). With --drop-errors the
replay gets a copy of the session without the error replies, and the decision records without the
requests that got them; the retry that succeeded takes over the reason and time of the first request
of its chain. --keep-errors replays the files as recorded.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
TSX = REPO / "plugin" / "node_modules" / ".bin" / "tsx"
ROW = re.compile(r"^call\s+(\d+) turn\s+(\d+): ran (\S+)\s+-> now (\S+)\s*(.*)$")


def trial_dirs(paths: list[Path]) -> list[Path]:
    out = []
    for p in paths:
        out += sorted(d for d in p.iterdir() if (d / "agent" / "router" / "decisions.jsonl").is_file()) \
            if not (p / "agent").is_dir() else [p]
    return out


def session_file(trial: Path) -> Path:
    (s,) = sorted((trial / "agent" / "pi" / "sessions").glob("*.jsonl"))
    return s


def _is_error_reply(record: dict) -> bool:
    m = record.get("message") or {}
    return record.get("type") == "message" and m.get("role") == "assistant" and m.get("stopReason") == "error"


def drop_error_replies(session_lines: list[str], decision_lines: list[str]) -> tuple[list[str], list[str], int]:
    """(session, decisions, dropped): the error replies removed from the session, and the call decisions
    that got them removed from the records; the next kept call takes the reason and ts of the first
    dropped one before it."""
    session, flags = [], []
    for line in session_lines:
        r = json.loads(line)
        if r.get("type") == "message" and (r.get("message") or {}).get("role") == "assistant":
            flags.append(_is_error_reply(r))
        if not _is_error_reply(r):
            session.append(line)
    decisions, call_i, carry = [], 0, None
    for line in decision_lines:
        d = json.loads(line)
        if (d.get("level") or "call") != "call":
            decisions.append(line)
            continue
        error = call_i < len(flags) and flags[call_i]
        call_i += 1
        if error:
            carry = carry or {"reason": d.get("reason"), "ts": d.get("ts")}
            continue
        if carry:
            d.update(carry)
            carry = None
        decisions.append(json.dumps(d))
    return session, decisions, sum(flags)


def run_replay(trial: Path, policy: Path, drop_errors: bool = True, scratch: Path | None = None) -> list[dict]:
    session, decisions = session_file(trial), trial / "agent/router/decisions.jsonl"
    if drop_errors:
        s, d, _ = drop_error_replies(session.read_text().splitlines(), decisions.read_text().splitlines())
        scratch = scratch or Path(tempfile.mkdtemp(prefix="replay-"))
        session, decisions = scratch / "session.jsonl", scratch / "decisions.jsonl"
        session.write_text("\n".join(s) + "\n")
        decisions.write_text("\n".join(d) + "\n")
    out = subprocess.run([str(TSX), str(REPO / "plugin/scripts/replay.ts"), str(session), str(decisions),
                          "--policy", str(policy), "--verbose"],
                         capture_output=True, text=True, timeout=600, check=True, cwd=REPO).stdout
    rows = []
    for line in out.splitlines():
        m = ROW.match(line)
        if m:
            rows.append({"call": int(m[1]), "turn": int(m[2]), "ran": m[3], "now": m[4],
                         "rules": [r for r in m[5].split(",") if r]})
    return rows


def assistant_usages(trial: Path, drop_errors: bool = True) -> list[dict]:
    out = []
    for line in session_file(trial).read_text().splitlines():
        r = json.loads(line)
        if r.get("type") == "message" and r["message"].get("role") == "assistant" \
                and not (drop_errors and _is_error_reply(r)):
            out.append(r["message"].get("usage") or {})
    return out


def modelled_cost(tiers: list[str], usages: list[dict], tier_model: dict[str, str], prices: dict) -> float:
    total, prev = 0.0, None
    for tier, u in zip(tiers, usages):
        p = prices[tier_model[tier]]
        cached = u.get("cacheRead", 0) if prev == tier else 0
        uncached = u.get("input", 0) + (u.get("cacheRead", 0) - cached) + u.get("cacheWrite", 0)
        total += (cached * p["cacheRead"] + uncached * p["input"] + u.get("output", 0) * p["output"]) / 1e6
        prev = tier
    return total


def switches(tiers: list[str]) -> int:
    return sum(1 for a, b in zip(tiers, tiers[1:]) if a != b)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--policy", type=Path, required=True)
    ap.add_argument("--pool", type=Path, default=REPO / "config/pool.json")
    ap.add_argument("--prices", type=Path, default=REPO / "config/prices.json")
    ap.add_argument("--keep-errors", action="store_true", help="replay the recorded files as they are")
    ap.add_argument("paths", type=Path, nargs="+", help="job or trial folders")
    a = ap.parse_args()
    drop = not a.keep_errors
    pool = json.loads(a.pool.read_text())
    tier_model = {t["name"]: f"{t['provider']}/{t['modelId']}" for t in pool["tiers"]}
    prices = json.loads(a.prices.read_text())["models"]

    print(f"policy: {a.policy}; error replies {'dropped' if drop else 'kept'}")
    print("| Trial | Calls | Changed | Large -> small | Small -> large | Switches ran -> now | "
          "Modelled cost ran -> now (published prices, est.) |")
    print("|---|---|---|---|---|---|---|")
    tot = {"calls": 0, "changed": 0, "down": 0, "up": 0, "sw_ran": 0, "sw_now": 0, "c_ran": 0.0, "c_now": 0.0}
    for trial in trial_dirs(a.paths):
        rows, usages = run_replay(trial, a.policy, drop), assistant_usages(trial, drop)
        if len(rows) != len(usages):
            raise SystemExit(f"{trial}: {len(rows)} replayed calls but {len(usages)} assistant messages")
        ran, now = [r["ran"] for r in rows], [r["now"] for r in rows]
        changed = [r for r in rows if r["ran"] != r["now"]]
        down = sum(1 for r in changed if r["ran"] == "large")
        c_ran, c_now = modelled_cost(ran, usages, tier_model, prices), modelled_cost(now, usages, tier_model, prices)
        rel = trial.relative_to(REPO) if trial.is_relative_to(REPO) else trial
        print(f"| `{rel.parent.name}` | {len(rows)} | {len(changed)} | {down} | {len(changed) - down} | "
              f"{switches(ran)} -> {switches(now)} | ${c_ran:.4f} -> ${c_now:.4f} |")
        for k, v in (("calls", len(rows)), ("changed", len(changed)), ("down", down), ("up", len(changed) - down),
                     ("sw_ran", switches(ran)), ("sw_now", switches(now)), ("c_ran", c_ran), ("c_now", c_now)):
            tot[k] += v
    pct = 100 * tot["changed"] / tot["calls"] if tot["calls"] else 0
    delta = 100 * (tot["c_now"] - tot["c_ran"]) / tot["c_ran"] if tot["c_ran"] else 0
    print(f"| **All** | {tot['calls']} | {tot['changed']} ({pct:.1f}%) | {tot['down']} | {tot['up']} | "
          f"{tot['sw_ran']} -> {tot['sw_now']} | ${tot['c_ran']:.4f} -> ${tot['c_now']:.4f} ({delta:+.1f}%) |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
