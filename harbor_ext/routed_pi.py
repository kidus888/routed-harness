"""Harbor agent that runs Pi with the routing plugin loaded.

Every configuration runs through this one agent, so A, B and the routed configurations differ only
in ROUTER_MODE, ROUTER_ENGINE and the -m model:

    A / B   ROUTER_MODE=off   -m <pinned model>     plugin loaded, records usage and the receipt
    D / E   ROUTER_MODE=auto  -m <A's model>        plugin selects routed/auto at session start

Use: harbor run -a harbor_ext.routed_pi:RoutedPi -m openrouter/anthropic/claude-sonnet-5.5 --ak version=1.8.0 ...
(Leave OPENROUTER_BASE_URL unset: with a base URL Harbor's adapter switches Pi to a generic
"harbor-endpoint" provider, which loses Pi's OpenRouter catalog, prices and cache handling.)

What it adds to Harbor's Pi adapter (harbor 0.28.0, harbor/agents/installed/pi.py):
  * configure(): uploads plugin/, policy/, config/ (and experiments/midrun/ if present) to
    /installed-agent/routed-harness, installs the plugin's runtime dependencies, and writes
    ~/.pi/agent/settings.json with cacheWarming "off" (the same for every configuration, so idle
    cache refreshes do not distort cost).
  * build_cli_flags(): adds --extension <plugin>, plus any ROUTER_EXTRA_EXTENSIONS (probe only).
  * exec_as_agent(): for the Pi run command only, adds ROUTER_* settings, the trace directory
    inside the agent logs, the run metadata, and the pool providers' API keys (KEY_NAMES; with the
    OpenRouter pool that is OPENROUTER_API_KEY alone). Pi.run() passes only the key of the -m model's
    provider (pi.py: env = dict(access.env)); a pool across direct providers needs all of them. Keys
    come from the host environment (Harbor loads --env-file into it) and never enter the job config.
    DAYTONA_API_KEY is never passed.
"""
from __future__ import annotations

import os
import shlex
import shutil
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any

from harbor.agents.installed.pi import Pi
from harbor.environments.base import BaseEnvironment

REPO = Path(__file__).resolve().parent.parent
REMOTE_ROOT = PurePosixPath("/installed-agent/routed-harness")
REMOTE_PLUGIN_ENTRY = REMOTE_ROOT / "plugin/src/index.ts"
KEY_NAMES = ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY")
PASSTHROUGH = ("ROUTER_MODE", "ROUTER_ENGINE", "ROUTER_CONFIG", "ROUTER_ATTEMPT")
PI_SETTINGS = '{"cacheWarming": "off"}'


def stage_upload(dest: Path, repo: Path = REPO) -> Path:
    """Copy what the sandbox needs (no node_modules, no tests) into dest."""
    plugin = dest / "plugin"
    plugin.mkdir(parents=True)
    for name in ("package.json", "package-lock.json"):
        shutil.copy2(repo / "plugin" / name, plugin / name)
    shutil.copytree(repo / "plugin" / "src", plugin / "src")
    shutil.copytree(repo / "policy", dest / "policy")
    shutil.copytree(repo / "config", dest / "config")
    if (repo / "experiments" / "midrun").is_dir():
        shutil.copytree(repo / "experiments" / "midrun", dest / "experiments" / "midrun")
    return dest


def trial_meta(logs_dir: Path, environ: dict[str, str]) -> dict[str, Any]:
    """Run metadata from the trial directory name: <task>__<suffix>/agent."""
    trial = logs_dir.parent.name
    task, _, suffix = trial.rpartition("__")
    return {
        "config": environ.get("ROUTER_CONFIG", "?"),
        "taskId": task or trial,
        "trial": trial,
        "attempt": environ.get("ROUTER_ATTEMPT", suffix or "1"),
    }


class RoutedPi(Pi):
    @staticmethod
    def name() -> str:
        return "routed-pi"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        mode = os.environ.get("ROUTER_MODE")
        if mode not in ("auto", "off"):
            # Refuse to guess: an unlabelled run could be routed when it should be pinned.
            raise ValueError(f"RoutedPi needs ROUTER_MODE=auto or off in the environment (got {mode!r})")

    async def configure(self, environment: BaseEnvironment) -> None:
        await super().configure(environment)
        with tempfile.TemporaryDirectory(prefix="routed-harness-") as tmp:
            staged = stage_upload(Path(tmp) / "routed-harness")
            await self.exec_as_root(environment, command=f"mkdir -p {shlex.quote(str(REMOTE_ROOT))}")
            await environment.upload_dir(staged, str(REMOTE_ROOT))
        if environment.default_user is not None:
            await self.exec_as_root(
                environment,
                command=f"chown -R {shlex.quote(str(environment.default_user))} {shlex.quote(str(REMOTE_ROOT))}",
            )
        await self.exec_as_agent(
            environment,
            command=(
                ". ~/.nvm/nvm.sh; "
                f"cd {shlex.quote(str(REMOTE_ROOT / 'plugin'))} && "
                "npm ci --omit=dev --ignore-scripts --no-audit --no-fund && "
                "mkdir -p ~/.pi/agent && "
                f"printf '%s\\n' {shlex.quote(PI_SETTINGS)} > ~/.pi/agent/settings.json"
            ),
        )

    def build_cli_flags(self) -> str:
        flags = [super().build_cli_flags(), f"--extension {shlex.quote(str(REMOTE_PLUGIN_ENTRY))}"]
        for path in filter(None, os.environ.get("ROUTER_EXTRA_EXTENSIONS", "").split(",")):
            flags.append(f"--extension {shlex.quote(path.strip())}")
        return " ".join(f for f in flags if f)

    def router_env(self, environ: dict[str, str] | None = None) -> dict[str, str]:
        """Variables added to the Pi run command."""
        environ = dict(os.environ if environ is None else environ)
        import json

        env = {k: environ[k] for k in PASSTHROUGH if k in environ}
        env["ROUTER_TRACE_DIR"] = str(self.environment_logs_dir / "router")
        env["ROUTER_RUN_META"] = json.dumps(trial_meta(self.logs_dir, environ))
        for k in KEY_NAMES:
            if environ.get(k):
                env[k] = environ[k]
        return env

    async def exec_as_agent(self, environment, command, env=None, cwd=None, timeout_sec=None):
        if "pi --print" in command:
            env = {**(env or {}), **self.router_env()}
        return await super().exec_as_agent(environment, command, env=env, cwd=cwd, timeout_sec=timeout_sec)
