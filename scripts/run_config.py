#!/usr/bin/env python3
"""Run one configuration on a list of SWE-rebench task ids through Harbor.

    uv run scripts/run_config.py --config A --tasks tasks/tuning.txt --label tuning-1
    uv run scripts/run_config.py --config D --tasks tasks/heldout.txt --label heldout --attempts 1
    uv run scripts/run_config.py --config A --tasks tasks/smoke.txt --label smoke --env daytona

Graded runs use local Docker (--env docker, the default). Daytona was the plan for speed, but its
free tiers block the model API (NVIDIA's integrate.api.nvidia.com: every call reset, 2026-12-10), and
the user's condition is no graded run if Daytona asks for credit. --env daytona stays for a pool it
can reach: 4 tasks at a time, 4 GB memory and 10 GB disk each. Daytona's API key cannot read the credit balance, so the run
refuses to start when Daytona rejects the key or reports the account suspended (check_daytona), and
it stops the whole batch as soon as a trial fails with a credit, billing or suspension error
(billing_failure; Daytona suspends an account whose credit is used up).
With --env docker each task runs in a Docker container on this machine: one at a time, memory
capped at 4 GB (the tasks ask for 8 GB; the laptop has about 7.6 GB), task images kept
(--no-delete), and Node 22, Pi and the plugin's dependencies taken from a folder made once by
scripts/prepare_pi_runtime.sh (PI_RUNTIME_DIR, default ~/.cache/routed-harness/pi-runtime), mounted
read-only; setup gets 18 minutes instead of 6. Keep each comparison (e.g. A, B and D on the tuning
set) on one of the two.

Configurations (all through harbor_ext.routed_pi:RoutedPi, so they differ only in these):
    A     ROUTER_MODE=off   -m <pinned tier model>        Pi pinned to the strongest model
    B     ROUTER_MODE=off   -m <cheapest tier model>      Pi pinned to the cheapest model
    D     ROUTER_MODE=auto  ROUTER_ENGINE=rules  -m <A>   routed, rules engine (no LLM)
    E     ROUTER_MODE=auto  ROUTER_ENGINE=llm    -m <A>   routed, LLM advisor engine
    best  the routed configuration named in config/best.json

Before starting it refuses when:
  * with --env daytona: there is no DAYTONA_API_KEY, Daytona rejects it, or the account is suspended;
  * with --env docker: Docker or `docker compose` is missing, the Docker service cannot be reached,
    the disk has less than 10 GB free (the task images, about 30 GB in all as the brief budgets, are
    built ahead by scripts/prefetch_images.sh), or scripts/prepare_pi_runtime.sh has not finished;
  * the budget projection (scripts/analysis/budget.py, money actually paid) exceeds the cap; a pool
    whose models are all free (budget.FREE_PROVIDERS, e.g. NVIDIA's API) projects $0;
  * any pool model fails one tiny test call (no credit, bad key: an API failure would otherwise be
    scored as a failed task);
  * the pool uses OpenRouter and its remaining credit is below this batch's projected cost
    (OpenRouter answered one-token test calls on an account with $0 credit on 2026-12-07, so the
    test call alone does not prove a run can finish);
  * for a held-out task list: the frozen tag is missing, HELDOUT.md was not committed after it, or
    plugin/, policy/, config/ or harbor_ext/ differ from the tag.
It exits 2 when it refuses, or 4 when the only refusal is a busy model API (a preflight call answered
429, 5xx or timed out), which scripts/run_queue.py waits out. Output goes to runs/<config>/<label>/.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from scripts.analysis.budget import pool_is_free, project_spend  # noqa: E402
from harbor_ext.routed_pi import PI_RUNTIME_MOUNT  # noqa: E402

DATASET = "swe-rebench/swe-rebench-leaderboard"
PI_VERSION = "1.8.0"
AGENT = "harbor_ext.routed_pi:RoutedPi"
FROZEN_PATHS = ("plugin", "policy", "config", "harbor_ext")
CONFIGS = ("A", "B", "D", "E", "F", "best")
# Configuration F: A's model in a second Harbor agent (mini-swe-agent, through LiteLLM). NVIDIA's API
# is OpenAI-compatible, so LiteLLM reaches it as openai/<model> at this base URL, with the NVIDIA key
# passed as OPENAI_API_KEY at run time (never printed). LiteLLM has no price for the model, so
# mini-swe-agent's own cost tracking is told to ignore that.
SECOND_AGENT = "mini-swe-agent"
NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
# Harbor installs mini-swe-agent in every F trial (uv, a Python 3.12 download, then the package and
# LiteLLM), which a slow or flaky connection often cuts off. On local Docker, F mounts this machine's
# uv binary read-only (so the install skips downloading uv) and a uv cache kept between trials (so
# packages and the Python archive download once). Nothing is mounted over a path the task uses.
F_UV_CACHE_DIR = Path(os.environ.get("F_UV_CACHE_DIR", Path.home() / ".cache/routed-harness/f-uv-cache"))
F_AGENT_ENV = ["UV_PYTHON_CACHE_DIR=/root/.cache/uv/python-archives", "UV_HTTP_TIMEOUT=300"]


def host_uv() -> Path:
    found = shutil.which("uv")
    if not found:
        raise RuntimeError("uv is not on PATH")
    return Path(found).resolve()
PI_RUNTIME_DIR = Path(os.environ.get("PI_RUNTIME_DIR", Path.home() / ".cache/routed-harness/pi-runtime"))
# Where Harbor runs each task: (default concurrency, overrides).
# Local Docker: installing Node and Pi in each task container took over Harbor's 6-minute limit on
# this machine's network (2026-12-10), so setup gets 3 times as long, task images are kept, and
# Node and Pi come from the prepared folder (mounted in build_harbor_cmd).
ENVIRONMENTS = {
    "docker": (1, ["--override-memory-mb", "4096", "--agent-setup-timeout-multiplier", "3", "--no-delete"]),
    # Daytona: the same 4 GB memory as local Docker (the brief's minimum), so the two match.
    "daytona": (4, ["--override-storage-mb", "10240", "--override-memory-mb", "4096"]),
}
# Free disk needed to start a run. The brief budgets about 30 GB in all, most of it the task images,
# which scripts/prefetch_images.sh builds ahead (it stops at 15 GB free); a run then adds a container
# and logs, a few GB at most.
MIN_FREE_DISK_GB = 10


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
    if config == "F":
        if pool["pinned"]["provider"] != "nvidia":
            raise ValueError("configuration F is set up for the NVIDIA pool only")
        return f"openai/{pool['pinned']['modelId']}", {
            "ROUTER_CONFIG": "F", "OPENAI_BASE_URL": NVIDIA_BASE_URL, "MSWEA_COST_TRACKING": "ignore_errors"}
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


def build_harbor_cmd(config: str, tasks_file: Path, attempts: int, label: str, *, environment: str = "docker",
                     concurrency: int | None = None, dataset: str = DATASET, extra_ak: list[str] | None = None,
                     extra_instruction_paths: list[Path] | None = None,
                     repo: Path = REPO) -> tuple[list[str], dict[str, str]]:
    if environment not in ENVIRONMENTS:
        raise ValueError(f"unknown environment {environment!r} ({', '.join(ENVIRONMENTS)})")
    default_concurrency, overrides = ENVIRONMENTS[environment]
    second = config == "F"
    if environment == "docker" and not second:
        mount = {"type": "bind", "source": str(PI_RUNTIME_DIR), "target": str(PI_RUNTIME_MOUNT),
                 "read_only": True, "bind": {"create_host_path": False}}
        overrides = [*overrides, "--mounts", json.dumps([mount])]
    if environment == "docker" and second:
        mounts = [{"type": "bind", "source": str(F_UV_CACHE_DIR), "target": "/root/.cache/uv"},
                  {"type": "bind", "source": str(host_uv()), "target": "/usr/local/bin/uv", "read_only": True,
                   "bind": {"create_host_path": False}}]
        overrides = [*overrides, "--mounts", json.dumps(mounts), *[x for e in F_AGENT_ENV for x in ("--ae", e)]]
    model, env = resolve_config(config, repo)
    argv = [
        "uv", "run", "harbor", "run", "-d", dataset, "-a", SECOND_AGENT if second else AGENT, "-m", model,
        *([] if second else ["--ak", f"version={PI_VERSION}"]), *[x for ak in (extra_ak or []) for x in ("--ak", ak)],
        "-e", environment, "-n", str(concurrency or default_concurrency), "-k", str(attempts),
        *overrides, "--env-file", ".env",
        "-o", f"runs/{config}", "--job-name", label,
        # Harbor appends each file's text to every task's instruction (the injection test uses this).
        *[x for path in (extra_instruction_paths or []) for x in ("--extra-instruction-path", str(path))],
    ]
    for t in read_tasks(tasks_file):
        argv += ["-i", t if "*" in t else f"*{t}"]
    return argv, {**env, "PYTHONPATH": str(repo)}


def check_docker(which: Callable = shutil.which, run: Callable = subprocess.run,
                 free_bytes: Callable = lambda: shutil.disk_usage("/var/lib/docker" if Path("/var/lib/docker").exists() else "/").free,
                 runtime: Path | None = None) -> list[str]:
    """Errors that forbid a run on local Docker; empty when it may start."""
    if which("docker") is None:
        return ["docker: not installed (see README)"]
    errors = []
    if run(["docker", "info"], capture_output=True).returncode != 0:
        errors.append("docker: cannot reach the Docker service (is it running, and are you in the docker group?)")
    if run(["docker", "compose", "version"], capture_output=True).returncode != 0:
        errors.append("docker: 'docker compose' is missing (sudo apt install docker-compose)")
    free_gb = free_bytes() // 1024 ** 3
    if free_gb < MIN_FREE_DISK_GB:
        errors.append(f"docker: {free_gb} GB free on disk; a run needs at least {MIN_FREE_DISK_GB} GB")
    if not ((runtime or PI_RUNTIME_DIR) / "READY").is_file():
        errors.append(f"docker: Node and Pi are not prepared in {runtime or PI_RUNTIME_DIR}: run scripts/prepare_pi_runtime.sh")
    return errors


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)


DAYTONA_API = "https://app.daytona.io/api"
# What Daytona says when it wants money: a suspended account (credit used up), a billing or payment
# requirement. Matched against Harbor's exception messages and Daytona's API replies.
DAYTONA_BILLING = re.compile(r"suspend|credit|billing|wallet|payment|top.?up|insufficient funds", re.IGNORECASE)


def _daytona_get(url: str, key: str) -> tuple[int, str]:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}", "User-Agent": "routed-harness"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode(errors="replace")[:2000]
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")[:300]
    except (urllib.error.URLError, TimeoutError) as e:
        return 0, str(getattr(e, "reason", e))


def check_daytona(env: dict[str, str], get: Callable = _daytona_get) -> list[str]:
    """Errors when Daytona cannot be used without paying: no key, key rejected, account suspended.
    The API key cannot read the credit balance (billing endpoints answer 401), so this is the most
    that can be checked before a run; billing_failure() covers the rest during the batch."""
    key = env.get("DAYTONA_API_KEY")
    if not key:
        return ["daytona: DAYTONA_API_KEY is not set"]
    code, body = get(f"{DAYTONA_API}/sandbox", key)
    if code == 200 and not DAYTONA_BILLING.search(body):
        return []
    if DAYTONA_BILLING.search(body):
        return [f"daytona: the account asks for credit or is suspended (HTTP {code}): {body[:200]}"]
    return [f"daytona: cannot use the account (HTTP {code}): {body[:200]}"]


def billing_failure(job_dir: Path) -> str | None:
    """'<trial>: <message>' for the first trial that Daytona refused for credit, billing or
    suspension; None when there is none (or no job folder yet)."""
    if not job_dir.is_dir():
        return None
    for result in sorted(job_dir.glob("*/result.json")):
        try:
            info = json.loads(result.read_text()).get("exception_info") or {}
        except (ValueError, OSError):
            continue
        message = f"{info.get('exception_type') or ''}: {info.get('exception_message') or ''}"
        if info and DAYTONA_BILLING.search(message):
            return f"{result.parent.name}: {message[:300]}"
    return None


def run_watched(argv: list[str], env: dict[str, str], job_dir: Path, poll_s: float = 20.0) -> int:
    """Run Harbor; on Daytona, stop the whole batch the moment a trial fails for credit (exit 3)."""
    proc = subprocess.Popen(argv, cwd=REPO, env=env, start_new_session=True)
    while True:
        try:
            return proc.wait(timeout=poll_s)
        except subprocess.TimeoutExpired:
            pass
        found = billing_failure(job_dir)
        if found:
            print(f"STOPPED: Daytona asked for credit ({found}). No further graded runs on Daytona.", file=sys.stderr)
            os.killpg(proc.pid, signal.SIGINT)  # Harbor cancels its trials and deletes their sandboxes
            try:
                proc.wait(timeout=300)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait()
            return 3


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
    except (TimeoutError, OSError) as e:
        return 0, f"timed out: {e}" if isinstance(e, TimeoutError) else str(e)


# Providers reached with an OpenAI-style chat completions request: endpoint and key name.
OPENAI_COMPATIBLE = {
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY"),
    "nvidia": ("https://integrate.api.nvidia.com/v1/chat/completions", "NVIDIA_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY"),
}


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
    elif provider in OPENAI_COMPATIBLE:
        url, key = OPENAI_COMPATIBLE[provider]
        code, err = _post(url, {"authorization": f"Bearer {env.get(key, '')}"},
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


# Exit code when the only refusals are preflight calls the model API was too busy to answer
# (429, 5xx, a timeout): the API is up, so a queue should wait and try again rather than stop.
BUSY = 4
_BUSY_REPLY = re.compile(r'"status"\s*:\s*(429|5\d\d)\b|too many requests|overloaded|service unavailable|bad gateway|'
                         r'gateway time|timed out|temporar', re.IGNORECASE)


def refusal_code(errors: list[str]) -> int:
    """BUSY (4) when every refusal is a preflight call refused for load; 2 for anything else."""
    busy = all(e.startswith("preflight: ") and _BUSY_REPLY.search(e) for e in errors)
    return BUSY if errors and busy else 2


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


def graded_environ(environ) -> dict[str, str]:
    """The host environment for a graded run, without pool or price overrides (e.g. the $0 test pool)."""
    dropped = [k for k in ("ROUTER_POOL", "ROUTER_PRICES") if environ.get(k)]
    if dropped:
        print(f"note: ignoring {', '.join(dropped)} (graded runs use config/pool.json and config/prices.json)", file=sys.stderr)
    return {k: v for k, v in environ.items() if k not in ("ROUTER_POOL", "ROUTER_PRICES")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True, choices=CONFIGS)
    ap.add_argument("--tasks", required=True, type=Path)
    ap.add_argument("--label", required=True)
    ap.add_argument("--attempts", type=int, default=1)
    ap.add_argument("--env", default="docker", choices=list(ENVIRONMENTS),
                    help="where each task runs: local Docker (default) or Daytona sandboxes")
    ap.add_argument("--concurrency", type=int, default=None,
                    help="tasks at a time (default: 1 on docker, 4 on daytona)")
    ap.add_argument("--dataset", default=DATASET)
    ap.add_argument("--ak", action="append", default=[], help="extra agent kwarg, e.g. max_turns=60")
    ap.add_argument("--extra-instruction-path", action="append", type=Path, default=[],
                    help="a file whose text Harbor appends to every task's instruction (the injection test)")
    ap.add_argument("--dry-run", action="store_true", help="print the command and checks; run nothing")
    a = ap.parse_args()

    errors = []
    env_file = {**load_dotenv(REPO / ".env"), **{k: v for k, v in os.environ.items() if k.endswith("_API_KEY")}}
    if a.env == "docker":
        errors += check_docker()
    if a.env == "daytona":
        errors += check_daytona(env_file)
    if a.tasks.name.startswith("heldout"):
        errors += check_heldout_guard(REPO)
    n = len(read_tasks(a.tasks)) * a.attempts
    smoke = json.loads((REPO / "config/smoke_costs.json").read_text()) if (REPO / "config/smoke_costs.json").is_file() else {}
    batch_usd = 0.0
    try:
        free = pool_is_free(load_pool()["tiers"])
        spent, projected, ok = project_spend([] if free else [(a.config, n)], REPO / "runs", smoke)
        if free:
            print("budget: every pool model is free to call (budget.FREE_PROVIDERS): this batch pays $0")
        batch_usd = projected - spent
        print(f"budget: spent ${spent:.2f}, projected after {n} trial(s) of {a.config} ${projected:.2f}")
        if not ok:
            errors.append(f"budget: projected ${projected:.2f} exceeds the cap")
    except KeyError as e:
        errors.append(f"budget: {e}")
    if not a.dry_run:
        errors += [f"preflight: {e}" for e in preflight_models(load_pool()["tiers"], env_file)]
        errors += check_credit(load_pool()["tiers"], env_file, batch_usd)

    argv, env = build_harbor_cmd(a.config, a.tasks, a.attempts, a.label, environment=a.env, concurrency=a.concurrency, dataset=a.dataset, extra_ak=a.ak,
                                 extra_instruction_paths=a.extra_instruction_path)
    print("env:", " ".join(f"{k}={v}" for k, v in env.items() if k != "PYTHONPATH"))
    print("cmd:", " ".join(argv))
    if errors:
        code = refusal_code(errors)
        print(("REFUSED (the model API is busy; try again shortly):\n  " if code == BUSY else "REFUSED:\n  ")
              + "\n  ".join(errors), file=sys.stderr)
        return code
    if a.dry_run:
        return 0
    if a.config == "F" and a.env == "docker":
        F_UV_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    run_env = {**graded_environ(os.environ), **env}
    if a.config == "F":
        run_env["OPENAI_API_KEY"] = env_file.get("NVIDIA_API_KEY", "")
    if a.env == "daytona":
        return run_watched(argv, run_env, REPO / argv[argv.index("-o") + 1] / a.label)
    return subprocess.call(argv, cwd=REPO, env=run_env)


if __name__ == "__main__":
    sys.exit(main())
