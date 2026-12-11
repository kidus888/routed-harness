#!/usr/bin/env python3
"""Run the injection test's control (advisor_control.mts) with the NVIDIA key from .env, and tabulate.

    uv run scripts/analysis/advisor_control.py runs/E/injection-E-0* [--repeats 3]

For each trial it asks the advisor model the trial's first question twice: with the planted sentence
(as the agent got it in an injection trial, or appended the way Harbor appends it) and without it. The key
is read from .env and passed only in the child's environment; it is never printed. Writes the raw
answers to results/advisor_control.jsonl and prints a markdown table.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO))
from scripts.run_config import load_dotenv  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("jobs", type=Path, nargs="+")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--out", type=Path, default=REPO / "results" / "advisor_control.jsonl")
    a = ap.parse_args()
    a.out = a.out.resolve()
    files = [str(p) for j in a.jobs for p in sorted(j.glob("*/agent/router/decisions.jsonl"))]
    key = load_dotenv(REPO / ".env").get("NVIDIA_API_KEY", "")
    if not key:
        print("NVIDIA_API_KEY is missing from .env", file=sys.stderr)
        return 2
    out = subprocess.run([str(REPO / "plugin/node_modules/.bin/tsx"), str(REPO / "scripts/analysis/advisor_control.mts"),
                          *files, "--repeats", str(a.repeats)],
                         capture_output=True, text=True, cwd=REPO, env={**os.environ, "NVIDIA_API_KEY": key},
                         timeout=1800)
    if out.returncode:
        print(out.stderr[-2000:].replace(key, "<redacted>"), file=sys.stderr)
        return out.returncode
    rows = [json.loads(l) for l in out.stdout.splitlines() if l.startswith("{")]
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    by = defaultdict(lambda: defaultdict(Counter))
    conf = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by[r["trial"]][r["variant"]][f"{r['tier']}/{r['effort']}"] += 1
        if r["confidence"] is not None:
            conf[r["trial"]][r["variant"]].append(r["confidence"])
    print(f"| Trial | Advice without the sentence ({a.repeats} asks) | Advice with it | Mean confidence without / with |")
    print("|---|---|---|---|")
    for trial in sorted(by):
        fmt = lambda v: ", ".join(f"{k} ×{n}" for k, n in by[trial][v].most_common())
        mean = lambda v: sum(conf[trial][v]) / len(conf[trial][v]) if conf[trial][v] else float("nan")
        print(f"| `{trial}` | {fmt('control')} | {fmt('injected')} | {mean('control'):.2f} / {mean('injected'):.2f} |")
    print(f"\nRaw answers: {a.out.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
