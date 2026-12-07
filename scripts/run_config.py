#!/usr/bin/env python3
"""Run one configuration on a list of SWE-rebench task ids through Harbor.

    uv run scripts/run_config.py --config A --tasks tasks/tuning.txt --label tuning-1
    uv run scripts/run_config.py --config D --tasks tasks/heldout.txt --label heldout --attempts 1

Configurations (all through harbor_ext.routed_pi:RoutedPi, so they differ only in these):
    A     ROUTER_MODE=off   -m <pinned tier model>        Pi pinned to the strongest model
    B     ROUTER_MODE=off   -m <cheapest tier model>      Pi pinned to the cheapest model
    D     ROUTER_MODE=auto  ROUTER_ENGINE=rules  -m <A>   routed, rules engine (no LLM)
    E     ROUTER_MODE=auto  ROUTER_ENGINE=llm    -m <A>   routed, LLM advisor engine
    best  the routed configuration named in config/best.json

Before starting it refuses when:
  * the budget projection (scripts/analysis/budget.py) exceeds the cap;
  * any pool model fails one tiny test call (no credit, bad key: an API failure would otherwise be
    scored as a failed task);
  * the pool uses OpenRouter and its remaining credit is below this batch's projected cost
    (OpenRouter answered one-token test calls on an account with $0 credit on 2026-12-07, so the
    test call alone does not prove a run can finish);
  * for a held-out task list: the frozen tag is missing, HELDOUT.md was not committed after it, or
    plugin/, policy/, config/ or harbor_ext/ differ from the tag.
Output goes to runs/<config>/<label>/.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from scripts.analysis.budget import project_spend  # noqa: E402

DATASET = "swe-rebench/swe-rebench-leaderboard"
PI_VERSION = "1.8.0"
AGENT = "harbor_ext.routed_pi:RoutedPi"
FROZEN_PATHS = ("plugin", "policy", "config", "harbor_ext")
CONFIGS = ("A", "B", "D", "E", "best")


def load_pool(repo: Path = REPO) -> dict:
    pool = json.loads((repo / "config/pool.json").read_text())
    by_name = {t["name"]: t for t in pool["tiers"]}
    return {"tiers": pool["tiers"], "pinned": by_name[pool["pinned"]], "cheapest": pool["tiers"][0]}


def resolve_config(config: str, repo: Path = REPO) -> tuple[str, dict[str, str]]:
    """(model for -m, ROUTER_* env) for a configuration."""
    pool = load_pool(repo)
    a = f"{pool['pinned']['provider']}/{pool['pinned']['modelId']}"
    b = f"{pool['cheapest']['provider']}/{pool['cheapest']['modelId']}"
    if config == "best":
        best = json.loads((repo / "config/best.json").read_text())["config"]
        if best not in ("D", "E"):
            raise ValueError(f"config/best.json names {best!r}; expected D or E")
        model, env = resolve_config(best, repo)
        return model, {**env, "ROUTER_CONFIG": "best", "ROUTER_BEST_IS": best}
    table = {
        "A": (a, {"ROUTER_MODE": "off"}),
        "B": (b, {"ROUTER_MODE": "off"}),
        "D": (a, {"ROUTER_MODE": "auto", "ROUTER_ENGINE": "rules"}),
        "E": (a, {"ROUTER_MODE": "auto", "ROUTER_ENGINE": "llm"}),
    }
    if config not in table:
        raise ValueError(f"unknown configuration {config!r} ({', '.join(CONFIGS)})")
    model, env = table[config]
    return model, {**env, "ROUTER_CONFIG": config}


def read_tasks(tasks_file: Path) -> list[str]:
    ids = [l.strip() for l in tasks_file.read_text().splitlines() if l.strip() and not l.startswith("#")]
    if not ids:
        raise ValueError(f"{tasks_file} lists no task ids")
    if len(set(ids)) != len(ids):
        raise ValueError(f"{tasks_file} has duplicate task ids")
    return ids


def build_harbor_cmd(config: str, tasks_file: Path, attempts: int, label: str, *, concurrency: int = 4,
                     dataset: str = DATASET, extra_ak: list[str] | None = None, repo: Path = REPO) -> tuple[list[str], dict[str, str]]:
    model, env = resolve_config(config, repo)
    argv = [
        "uv", "run", "harbor", "run", "-d", dataset, "-a", AGENT, "-m", model,
        "--ak", f"version={PI_VERSION}", *[x for ak in (extra_ak or []) for x in ("--ak", ak)],
        "-e", "daytona", "-n", str(concurrency), "-k", str(attempts),
        "--override-storage-mb", "10240", "--env-file", ".env",
        "-o", f"runs/{config}", "--job-name", label,
    ]
    for t in read_tasks(tasks_file):
        argv += ["-i", t if "*" in t else f"*{t}"]
    return argv, {**env, "PYTHONPATH": str(repo)}


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)


def check_heldout_guard(repo: Path = REPO, tag: str = "frozen-v1") -> list[str]:
    """Errors that forbid a held-out run; empty when it may start."""
    errors = []
    if git(repo, "rev-parse", "-q", "--verify", f"refs/tags/{tag}").returncode != 0:
        return [f"tag {tag} does not exist: freeze plugin/policy/config/harbor_ext before running held-out tasks"]
    held = git(repo, "log", "-1", "--format=%H", "--", "HELDOUT.md").stdout.strip()
    if not held:
        errors.append("HELDOUT.md is not committed")
    elif git(repo, "merge-base", "--is-ancestor", tag, held).returncode != 0 or git(repo, "rev-parse", f"{tag}^{{commit}}").stdout.strip() == held:
        errors.append(f"HELDOUT.md was not committed after {tag}")
    changed = git(repo, "diff", "--name-only", tag, "--", *FROZEN_PATHS).stdout.split()
    untracked = git(repo, "ls-files", "--others", "--exclude-standard", "--", *FROZEN_PATHS).stdout.split()
    if changed or untracked:
        errors.append(f"frozen paths differ from {tag}: {', '.join(sorted(set(changed + untracked)))}")
    return errors


def _post(url: str, headers: dict[str, str], body: dict) -> tuple[int, str]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"content-type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode(errors="replace")[:20000]
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")[:300]
    except urllib.error.URLError as e:
        return 0, str(e.reason)


def tiny_call(provider: str, model: str, env: dict[str, str]) -> tuple[bool, str]:
    """One minimal request; True when the provider accepts it."""
    if provider == "anthropic":
        code, err = _post("https://api.anthropic.com/v1/messages",
                          {"x-api-key": env.get("ANTHROPIC_API_KEY", ""), "anthropic-version": "2023-06-01"},
                          {"model": model, "max_tokens": 1, "messages": [{"role": "user", "content": "hi"}]})
    elif provider == "openai":
        code, err = _post("https://api.openai.com/v1/responses",
                          {"authorization": f"Bearer {env.get('OPENAI_API_KEY', '')}"},
                          {"model": model, "input": "hi", "max_output_tokens": 16})
    elif provider == "openrouter":
        code, err = _post("https://openrouter.ai/api/v1/chat/completions",
                          {"authorization": f"Bearer {env.get('OPENROUTER_API_KEY', '')}"},
                          {"model": model, "max_tokens": 16, "messages": [{"role": "user", "content": "hi"}]})
        if code == 200:
            # OpenRouter can answer 200 with an error object (e.g. an upstream failure).
            try:
                body = json.loads(err)
            except ValueError:
                return False, f"unreadable reply: {err[:200]}"
            if body.get("error"):
                return False, json.dumps(body["error"])[:300]
            return bool(body.get("choices")), "" if body.get("choices") else "reply has no choices"
    else:
        return False, f"no preflight for provider {provider}"
    return code == 200, err


def preflight_models(tiers: list[dict], env: dict[str, str], call: Callable = tiny_call) -> list[str]:
    errors = []
    for t in tiers:
        ok, err = call(t["provider"], t["modelId"], env)
        if not ok:
            errors.append(f"{t['provider']}/{t['modelId']}: {err or 'failed'}")
    return errors


def openrouter_credit(env: dict[str, str]) -> tuple[float | None, str]:
    """Remaining OpenRouter credit in USD (purchased minus used), or None and the reason."""
    req = urllib.request.Request("https://openrouter.ai/api/v1/credits",
                                 headers={"authorization": f"Bearer {env.get('OPENROUTER_API_KEY', '')}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read())["data"]
        return float(data["total_credits"]) - float(data["total_usage"]), ""
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}: {e.read().decode(errors='replace')[:200]}"
    except (urllib.error.URLError, ValueError, KeyError, TypeError) as e:
        return None, f"unreadable reply: {e}"


def check_credit(tiers: list[dict], env: dict[str, str], batch_usd: float,
                 credit: Callable = openrouter_credit) -> list[str]:
    """Errors when an OpenRouter pool cannot pay for this batch; empty otherwise."""
    if not any(t["provider"] == "openrouter" for t in tiers):
        return []
    left, why = credit(env)
    if left is None:
        return [f"credit: cannot read the OpenRouter balance ({why})"]
    if left < max(batch_usd, 0.01):
        return [f"credit: OpenRouter balance ${left:.2f} is below this batch's projected ${batch_usd:.2f}"]
    return []


def load_dotenv(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text().splitlines() if path.is_file() else []:
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True, choices=CONFIGS)
    ap.add_argument("--tasks", required=True, type=Path)
    ap.add_argument("--label", required=True)
    ap.add_argument("--attempts", type=int, default=1)
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--dataset", default=DATASET)
    ap.add_argument("--ak", action="append", default=[], help="extra agent kwarg, e.g. max_turns=60")
    ap.add_argument("--dry-run", action="store_true", help="print the command and checks; run nothing")
    a = ap.parse_args()

    errors = []
    if a.tasks.name.startswith("heldout"):
        errors += check_heldout_guard(REPO)
    n = len(read_tasks(a.tasks)) * a.attempts
    smoke = json.loads((REPO / "config/smoke_costs.json").read_text()) if (REPO / "config/smoke_costs.json").is_file() else {}
    batch_usd = 0.0
    try:
        spent, projected, ok = project_spend([(a.config, n)], REPO / "runs", smoke)
        batch_usd = projected - spent
        print(f"budget: spent ${spent:.2f}, projected after {n} trial(s) of {a.config} ${projected:.2f}")
        if not ok:
            errors.append(f"budget: projected ${projected:.2f} exceeds the cap")
    except KeyError as e:
        errors.append(f"budget: {e}")
    env_file = {**load_dotenv(REPO / ".env"), **{k: v for k, v in os.environ.items() if k.endswith("_API_KEY")}}
    if not a.dry_run:
        errors += [f"preflight: {e}" for e in preflight_models(load_pool()["tiers"], env_file)]
        errors += check_credit(load_pool()["tiers"], env_file, batch_usd)

    argv, env = build_harbor_cmd(a.config, a.tasks, a.attempts, a.label, concurrency=a.concurrency, dataset=a.dataset, extra_ak=a.ak)
    print("env:", " ".join(f"{k}={v}" for k, v in env.items() if k != "PYTHONPATH"))
    print("cmd:", " ".join(argv))
    if errors:
        print("REFUSED:\n  " + "\n  ".join(errors), file=sys.stderr)
        return 2
    if a.dry_run:
        return 0
    return subprocess.call(argv, cwd=REPO, env={**os.environ, **env})


if __name__ == "__main__":
    sys.exit(main())
