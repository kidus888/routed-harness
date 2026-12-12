#!/usr/bin/env python3
"""Turn the graded Harbor runs into result tables and decision traces.

    uv run scripts/analysis/collect.py            # reads runs/, writes results/ and traces/

Graded runs are the jobs runs/<config>/<set>-<config>-<NN>/ whose set is tuning, heldout or
injection (smoke runs and runs/smoke/ are left out). For every trial it writes:

  results/trials.csv   one row per trial: outcome, validity (scripts/analysis/trial_health.py),
                       tokens, cost three ways, cache hit rate, calls, rate-limited calls, switches,
                       sub-tasks, time, plugin and policy versions, and the trial's folder.
  results/calls.csv    one row per LLM request the plugin saw (agent calls, sub-task calls and
                       advisor calls), with latency and provider-reported tokens.
  traces/<config>/<set>/<trial>.jsonl
                       one line per routing decision: the plugin's decision record (engine input
                       and output, the policy rules and floors that fired, the stay and switch
                       estimates), joined with the usage the provider reported for that decision's
                       request and with the task's outcome. The task text, which the plugin repeats
                       in every record, is replaced by its length and SHA-256; "source" points to
                       the full record in runs/.

Costs, per trial and split into cached input, uncached input, cache writes and output:
  paid        what was paid: $0 for providers in budget.FREE_PROVIDERS (the NVIDIA free API).
  published   at the published prices of the pool models (config/prices.json). An ESTIMATE:
              NVIDIA's free API has no price; these are the same models' listed prices elsewhere.
  reference   every token repriced at config/prices.json's reference model, the model assumed to
              be what Copperline runs today. An ESTIMATE; it measures token volume, not routing,
              because it prices both tiers alike.
A model missing from config/prices.json raises ValueError naming it, so no cost is silently zero.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

try:
    from scripts.analysis.budget import is_free_model
    from scripts.analysis.trial_health import check_trial, is_mini_swe
except ImportError:  # run as a script from scripts/analysis/
    from budget import is_free_model
    from trial_health import check_trial, is_mini_swe

REPO = Path(__file__).resolve().parent.parent.parent
GRADED_SETS = ("tuning", "heldout", "injection")
JOB_RE = re.compile(r"^(?P<set>[a-z]+)-(?P<config>[A-Za-z]+)-(?P<n>\d+)$")
PARTS = ("cachedInput", "uncachedInput", "cacheWrite", "output")

TRIAL_FIELDS = [
    "config", "set", "job", "trial", "task_id", "valid", "invalid_reason", "agent_timeout", "passed", "reward",
    "plugin_version", "policy_version", "mode", "engine",
    "calls", "error_calls", "rate_limited_calls", "decisions", "switches", "subtasks", "advisor_calls",
    "tokens_uncached_in", "tokens_cached_in", "tokens_cache_write", "tokens_output", "cache_hit_rate",
    "usd_paid",
    "usd_published", "usd_published_cached_in", "usd_published_uncached_in", "usd_published_cache_write",
    "usd_published_output",
    "usd_reference", "usd_reference_cached_in", "usd_reference_uncached_in", "usd_reference_cache_write",
    "usd_reference_output",
    "pinned_estimate_usd", "trial_s", "agent_s", "decide_ms", "started_at", "run_path",
]
CALL_FIELDS = ["config", "set", "trial", "task_id", "decision_id", "kind", "model", "stop_reason",
               "latency_ms", "pi_duration_ms", "uncached_in", "cached_in", "cache_write", "output", "ts"]


def load_prices(path: Path) -> tuple[dict, str]:
    data = json.loads(path.read_text())
    return data["models"], data["reference"]["model"]


def price_tokens(model: str, usage: dict, prices: dict) -> dict[str, float]:
    """Cost of one request's tokens at a model's prices (USD per 1M tokens), split by part."""
    if model not in prices:
        raise ValueError(f"no price for model {model!r} in config/prices.json")
    p = prices[model]
    return {
        "cachedInput": usage.get("cacheRead", 0) * p["cacheRead"] / 1e6,
        "uncachedInput": usage.get("input", 0) * p["input"] / 1e6,
        "cacheWrite": usage.get("cacheWrite", 0) * p["cacheWrite"] / 1e6,
        "output": usage.get("output", 0) * p["output"] / 1e6,
    }


def _seconds(start: str | None, end: str | None) -> float | None:
    if not start or not end:
        return None
    parse = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))
    return round((parse(end) - parse(start)).total_seconds(), 1)


def _jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(errors="replace").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def _pi_assistant_messages(pi_txt: Path) -> list[dict]:
    """The assistant messages of Pi's agent session, in order (Pi's --mode json event stream)."""
    if not pi_txt.is_file():
        return []
    out = []
    for line in pi_txt.read_text(errors="replace").splitlines():
        if '"message_end"' not in line:
            continue
        try:
            msg = json.loads(line).get("message") or {}
        except ValueError:
            continue
        if msg.get("role") == "assistant":
            out.append(msg)
    return out


def _rate_limited(pi_txt: Path) -> int:
    """Assistant messages Pi recorded as a 429 from the provider (each was retried or ended the run)."""
    if not pi_txt.is_file():
        return 0
    n = 0
    for line in pi_txt.read_text(errors="replace").splitlines():
        if '"message_end"' not in line:
            continue
        try:
            msg = json.loads(line).get("message") or {}
        except ValueError:
            continue
        if msg.get("role") == "assistant" and msg.get("stopReason") == "error" \
                and str(msg.get("errorMessage", "")).startswith("429"):
            n += 1
    return n


def _ts_seconds(value) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _message_ts(m: dict) -> float | None:
    for v in (m.get("timestamp"), m.get("created_at"), (m.get("extra") or {}).get("timestamp")):
        t = _ts_seconds(v)
        if t is not None:
            return t
    return None


def mini_swe_usages(trial: Path) -> tuple[list[dict], dict[int, float], int]:
    """Configuration F (mini-swe-agent): usage records in the plugin's shape, one per model reply, from
    the agent's trajectory; each reply's duration (its timestamp minus the previous message's), keyed by
    position; and how many requests LiteLLM retried after a 429 (from the agent's log)."""
    path = trial / "agent" / "mini-swe-agent.trajectory.json"
    if not path.is_file():
        return [], {}, 0
    traj = json.loads(path.read_text())
    name = str((((traj.get("info") or {}).get("config") or {}).get("model") or {}).get("model_name") or "")
    model = name.removeprefix("openai/")  # LiteLLM's OpenAI-compatible prefix; the provider is NVIDIA
    usages, durations, prev_ts = [], {}, None
    for m in traj.get("messages") or []:
        ts = _message_ts(m)
        usage = ((m.get("extra") or {}).get("response") or {}).get("usage") or {}
        if m.get("role") == "assistant" and usage:
            prompt = usage.get("prompt_tokens") or 0
            cached = ((usage.get("prompt_tokens_details") or {}).get("cached_tokens")) or 0
            if ts is not None and prev_ts is not None:
                durations[len(usages)] = round((ts - prev_ts) * 1000)
            usages.append({
                "kind": "call", "provider": "nvidia", "model": model, "stopReason": "stop",
                "usage": {"input": prompt - cached, "cacheRead": cached, "cacheWrite": 0,
                          "output": usage.get("completion_tokens") or 0},
                "ts": datetime.fromtimestamp(ts, tz=timezone.utc).isoformat() if ts is not None else None,
            })
        if ts is not None:
            prev_ts = ts
    log = trial / "agent" / "mini-swe-agent.txt"
    retried = log.read_text(errors="replace").count("raised RateLimitError") if log.is_file() else 0
    return usages, durations, retried


def graded_jobs(runs_dir: Path) -> list[tuple[str, str, Path]]:
    """(config, set, job dir) for every graded job under runs/<config>/."""
    jobs = []
    for config_dir in sorted(p for p in runs_dir.iterdir() if p.is_dir() and p.name != "smoke"):
        for job in sorted(p for p in config_dir.iterdir() if p.is_dir()):
            m = JOB_RE.match(job.name)
            if m and m["set"] in GRADED_SETS and m["config"] == config_dir.name:
                jobs.append((config_dir.name, m["set"], job))
    return jobs


def trial_dirs(job: Path) -> list[Path]:
    """Finished trials of a job (a trial still running has no finished_at yet)."""
    out = []
    for p in sorted(job.iterdir()):
        try:
            if p.is_dir() and json.loads((p / "result.json").read_text()).get("finished_at"):
                out.append(p)
        except (OSError, ValueError):
            pass
    return out


def strip_task_text(decision: dict) -> dict:
    """The decision record with the repeated task text replaced by its length and SHA-256."""
    d = json.loads(json.dumps(decision))
    feats = (((d.get("engine") or {}).get("input") or {}).get("features") or {})
    text = feats.get("taskText")
    if isinstance(text, str):
        feats["taskText"] = {"chars": len(text), "sha256": hashlib.sha256(text.encode()).hexdigest()}
    return d


def collect_trial(config: str, set_name: str, job: Path, trial: Path, prices: dict, reference: str,
                  repo: Path) -> tuple[dict, list[dict], list[dict]]:
    """(trials.csv row, calls.csv rows, trace lines) for one trial."""
    result = json.loads((trial / "result.json").read_text())
    health = check_trial(trial)
    reward = ((result.get("verifier_result") or {}).get("rewards") or {}).get("reward")
    passed = health.valid and reward is not None and float(reward) >= 1.0
    task_id = (result.get("task_name") or "").rpartition("/")[2] or health.task
    router = trial / "agent" / "router"
    loaded = json.loads((router / "loaded.json").read_text()) if (router / "loaded.json").is_file() else {}
    receipt = json.loads((router / "receipt.json").read_text()) if (router / "receipt.json").is_file() else {}
    decisions = _jsonl(router / "decisions.jsonl")
    usages = _jsonl(router / "usage.jsonl")
    rel = trial.relative_to(repo) if trial.is_relative_to(repo) else trial

    tokens = {"input": 0, "cacheRead": 0, "cacheWrite": 0, "output": 0}
    published = dict.fromkeys(PARTS, 0.0)
    ref = dict.fromkeys(PARTS, 0.0)
    paid = 0.0
    # Latency per call comes from Pi's own durationMs, the same measure in every configuration (the
    # plugin times a request only when it routed it, so configurations A and B have no plugin latency).
    # Agent-call usage records and Pi's assistant messages are matched in order; when the counts differ
    # the Pi duration is left blank.
    mini = is_mini_swe(trial)
    if mini:
        usages, by_pos, rate_limited = mini_swe_usages(trial)
        durations = {id(u): by_pos[i] for i, u in enumerate(usages) if i in by_pos}
    else:
        rate_limited = _rate_limited(trial / "agent" / "pi.txt")
        pi_msgs = _pi_assistant_messages(trial / "agent" / "pi.txt")
        agent_calls = [u for u in usages if u.get("kind") == "call"]
        durations = {id(u): m.get("durationMs") for u, m in zip(agent_calls, pi_msgs)} \
            if len(agent_calls) == len(pi_msgs) else {}
    calls = []
    for u in usages:
        model = f"{u['provider']}/{u['model']}"
        usage = u.get("usage") or {}
        for k in tokens:
            tokens[k] += usage.get(k, 0)
        pub = price_tokens(model, usage, prices)
        for k in PARTS:
            published[k] += pub[k]
        rp = price_tokens(reference, usage, prices)
        for k in PARTS:
            ref[k] += rp[k]
        if not is_free_model(model):
            paid += sum(pub.values())
        calls.append({
            "config": config, "set": set_name, "trial": trial.name, "task_id": task_id,
            "decision_id": u.get("decisionId"), "kind": u.get("kind"), "model": model,
            "stop_reason": u.get("stopReason"), "latency_ms": u.get("latencyMs"),
            "pi_duration_ms": durations.get(id(u), ""),
            "uncached_in": usage.get("input", 0), "cached_in": usage.get("cacheRead", 0),
            "cache_write": usage.get("cacheWrite", 0), "output": usage.get("output", 0), "ts": u.get("ts"),
        })
    prompt = tokens["input"] + tokens["cacheRead"] + tokens["cacheWrite"]
    outcome = {"passed": passed, "reward": reward, "valid": health.valid, "invalidReason": health.reason}
    row = {
        "config": config, "set": set_name, "job": job.name, "trial": trial.name, "task_id": task_id,
        "valid": health.valid, "invalid_reason": health.reason or "", "agent_timeout": health.agent_timeout,
        "passed": passed, "reward": reward,
        "plugin_version": loaded.get("pluginVersion", ""), "policy_version": loaded.get("policyVersion", ""),
        "mode": "mini-swe-agent" if mini else loaded.get("mode", ""), "engine": loaded.get("engine", ""),
        "calls": sum(1 for u in usages if u.get("kind") == "call"),
        "error_calls": sum(1 for u in usages if u.get("stopReason") == "error"),
        "rate_limited_calls": rate_limited,
        "decisions": len(decisions),
        "switches": sum(1 for d in decisions if (d.get("policy") or {}).get("switched")),
        "subtasks": sum(1 for d in decisions if d.get("level") == "subtask"),
        "advisor_calls": sum(1 for u in usages if u.get("kind") == "advisor"),
        "tokens_uncached_in": tokens["input"], "tokens_cached_in": tokens["cacheRead"],
        "tokens_cache_write": tokens["cacheWrite"], "tokens_output": tokens["output"],
        "cache_hit_rate": round(tokens["cacheRead"] / prompt, 4) if prompt else "",
        "usd_paid": round(paid, 6),
        "usd_published": round(sum(published.values()), 6),
        "usd_published_cached_in": round(published["cachedInput"], 6),
        "usd_published_uncached_in": round(published["uncachedInput"], 6),
        "usd_published_cache_write": round(published["cacheWrite"], 6),
        "usd_published_output": round(published["output"], 6),
        "usd_reference": round(sum(ref.values()), 6),
        "usd_reference_cached_in": round(ref["cachedInput"], 6),
        "usd_reference_uncached_in": round(ref["uncachedInput"], 6),
        "usd_reference_cache_write": round(ref["cacheWrite"], 6),
        "usd_reference_output": round(ref["output"], 6),
        "pinned_estimate_usd": receipt.get("pinnedEstimateUsd", ""),
        "trial_s": _seconds(result.get("started_at"), result.get("finished_at")),
        "agent_s": _seconds((result.get("agent_execution") or {}).get("started_at"),
                            (result.get("agent_execution") or {}).get("finished_at")),
        "decide_ms": sum((d.get("decideMs") or 0) for d in decisions),
        "started_at": result.get("started_at", ""),
        "run_path": str(rel),
    }
    by_decision: dict[str, list[dict]] = {}
    for u in usages:
        by_decision.setdefault(u.get("decisionId"), []).append(u)
    src = str(rel / "agent" / "router" / "decisions.jsonl")
    traces = []
    for i, d in enumerate(decisions, start=1):
        traces.append({
            "schema": "route-trace/1", "config": config, "set": set_name, "job": job.name,
            "trial": trial.name, "taskId": task_id,
            "decision": strip_task_text(d),
            "usage": by_decision.get(d.get("decisionId"), []),
            "outcome": outcome,
            "source": {"file": src, "line": i},
        })
    return row, calls, traces


def collect_runs(runs_dir: Path, prices_path: Path, out_dir: Path, traces_dir: Path,
                 repo: Path = REPO) -> tuple[list[dict], list[dict]]:
    prices, reference = load_prices(prices_path)
    rows, all_calls = [], []
    for config, set_name, job in graded_jobs(runs_dir):
        for trial in trial_dirs(job):
            row, calls, traces = collect_trial(config, set_name, job, trial, prices, reference, repo)
            rows.append(row)
            all_calls += calls
            out = traces_dir / config / set_name / f"{trial.name}.jsonl"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text("".join(json.dumps(t, separators=(",", ":")) + "\n" for t in traces))
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, fields, data in (("trials.csv", TRIAL_FIELDS, rows), ("calls.csv", CALL_FIELDS, all_calls)):
        with (out_dir / name).open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(data)
    return rows, all_calls


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--runs", type=Path, default=REPO / "runs")
    ap.add_argument("--prices", type=Path, default=REPO / "config" / "prices.json")
    ap.add_argument("--out", type=Path, default=REPO / "results")
    ap.add_argument("--traces", type=Path, default=REPO / "traces")
    a = ap.parse_args()
    rows, calls = collect_runs(a.runs, a.prices, a.out, a.traces)
    valid = sum(1 for r in rows if r["valid"])
    print(f"{len(rows)} trials ({valid} valid), {len(calls)} calls -> {a.out}/trials.csv, {a.out}/calls.csv, {a.traces}/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
