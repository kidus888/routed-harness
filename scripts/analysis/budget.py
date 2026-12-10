#!/usr/bin/env python3
"""Spend so far and the projected spend of a batch, against the week's API cap.

Spend is money actually paid. Per trial it comes from the plugin's receipt
(agent/router/receipt.json: each model's cost at the prices in config/prices.json), leaving out
models that cost nothing to call (FREE_PROVIDERS, and OpenRouter's ":free" models); without a
receipt it falls back to Harbor's agent_result.cost_usd (Pi's catalog price). The receipt's
published-price total stays the reports' estimate; it is not money spent. Spent counts every trial; cost per task for a configuration is the mean of its valid
trials (trial_health.py: a run cut short by Harbor or the network looks cheaper than a real one);
before a configuration has run, the smoke-run estimate is used, and a routed configuration with neither is
costed at (A + B) / 2.

    projected = spent + sum(n_trials * cost_per_task(config)) * MARGIN

Usage: budget.py [--runs runs] [--plan A=20 B=20]
"""
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

try:
    from scripts.analysis.trial_health import check_trial
except ImportError:  # run as a script from scripts/analysis/
    from trial_health import check_trial

CAP_USD = 45.0
MARGIN = 1.3
ROUTED = {"D", "E", "best"}
# Providers whose API calls cost nothing: NVIDIA's API (build.nvidia.com) is free and rate limited
# (no credits since 2025). Used since 2026-12-10, when the OpenRouter account could not be funded.
FREE_PROVIDERS = ("nvidia",)


def is_free_model(key: str) -> bool:
    """True for a provider/model key whose calls cost nothing."""
    return key.split("/", 1)[0] in FREE_PROVIDERS or key.endswith(":free")


def pool_is_free(tiers: list[dict]) -> bool:
    return all(is_free_model(f"{t['provider']}/{t['modelId']}") for t in tiers)


def paid_usd(receipt: dict) -> float:
    """Money paid for a trial: the receipt's per-model costs, free models left out."""
    mix = receipt.get("modelMix")
    if mix is None:
        return float(receipt["usd"]["total"])
    return float(sum(m["usd"] for m in mix if not is_free_model(m["model"])))


def trial_costs(runs_dir: Path, valid_only: bool = False) -> dict[str, list[float]]:
    """Cost of every trial in runs_dir (or only the valid ones), grouped by configuration."""
    out: dict[str, list[float]] = {}
    for result in runs_dir.rglob("result.json"):
        trial = result.parent
        if not (trial / "agent").is_dir():
            continue  # job-level result.json
        if valid_only and not check_trial(trial).valid:
            continue
        cost = None
        config = None
        receipt = trial / "agent" / "router" / "receipt.json"
        loaded = trial / "agent" / "router" / "loaded.json"
        if receipt.is_file():
            cost = paid_usd(json.loads(receipt.read_text()))
        if loaded.is_file():
            config = json.loads(loaded.read_text()).get("runMeta", {}).get("config")
        if cost is None:
            ar = json.loads(result.read_text()).get("agent_result") or {}
            cost = ar.get("cost_usd") or 0.0
        out.setdefault(config or "?", []).append(float(cost))
    return out


def cost_per_task(config: str, measured: dict[str, list[float]], smoke: dict[str, float]) -> float:
    if measured.get(config):
        return statistics.mean(measured[config])
    if config in smoke:
        return smoke[config]
    if config in ROUTED:
        a, b = cost_per_task("A", measured, smoke), cost_per_task("B", measured, smoke)
        return (a + b) / 2
    raise KeyError(f"no cost estimate for configuration {config!r}: run a smoke trial or add it to smoke costs")


def project_spend(plan: list[tuple[str, int]], runs_dir: Path, smoke_costs: dict[str, float], cap: float = CAP_USD) -> tuple[float, float, bool]:
    spent = sum(sum(v) for v in trial_costs(runs_dir).values()) if runs_dir.exists() else 0.0
    measured = trial_costs(runs_dir, valid_only=True) if runs_dir.exists() else {}
    batch = sum(n * cost_per_task(cfg, measured, smoke_costs) for cfg, n in plan)
    projected = spent + batch * MARGIN
    return spent, projected, projected <= cap


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=Path, default=Path("runs"))
    ap.add_argument("--smoke", type=Path, default=Path("config/smoke_costs.json"))
    ap.add_argument("--plan", nargs="*", default=[], help="CONFIG=N_TRIALS ...")
    a = ap.parse_args()
    smoke = json.loads(a.smoke.read_text()) if a.smoke.is_file() else {}
    plan = [(p.split("=")[0], int(p.split("=")[1])) for p in a.plan]
    measured, valid = trial_costs(a.runs), trial_costs(a.runs, valid_only=True)
    for cfg, costs in sorted(measured.items()):
        per_task = f"${statistics.mean(valid[cfg]):.3f} per valid task" if valid.get(cfg) else "no valid trials"
        print(f"{cfg:>8}: {len(costs)} trials ({len(valid.get(cfg, []))} valid), ${sum(costs):.2f} total, {per_task}")
    spent, projected, ok = project_spend(plan, a.runs, smoke)
    print(f"spent ${spent:.2f}; projected after this plan ${projected:.2f} (x{MARGIN} margin); cap ${CAP_USD:.2f}: {'OK' if ok else 'OVER CAP'}")


if __name__ == "__main__":
    main()
