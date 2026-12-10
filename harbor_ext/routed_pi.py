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
    ~/.pi/agent/settings.json (PI_SETTINGS, the same for every configuration): cacheWarming "off", so
    idle cache refreshes do not distort cost, and 8 automatic retries instead of Pi's 3, so a
    connection that drops for up to about 4 minutes does not end the session.
  * build_cli_flags(): adds --extension <plugin>, plus any ROUTER_EXTRA_EXTENSIONS (probe only).
  * exec_as_agent(): for the Pi run command only, adds ROUTER_* settings, the trace directory
    inside the agent logs, the run metadata, and the pool providers' API keys (KEY_NAMES, those set on
    the host). Pi.run() passes only the key of the -m model's provider, and none at all for providers
    Harbor does not know, such as nvidia (pi.py: env = dict(access.env)), so RoutedPi adds them. Keys
    come from the host environment (Harbor loads --env-file into it) and never enter the job config.
    DAYTONA_API_KEY is never passed.
  * install(): when a folder made by scripts/prepare_pi_runtime.sh is mounted at /opt/pi-runtime
    (run_config.py --env docker does this), uses its Node 22 and Pi instead of downloading them in
    every task container; configure() likewise copies the plugin's prepared dependencies when the
    lock file matches. Without the folder (Daytona) both download exactly as Harbor's adapter does.
"""
from __future__ import annotations

import json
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
KEY_NAMES = ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "NVIDIA_API_KEY", "GROQ_API_KEY")
# Pi provider ids that Harbor's model-name parser does not know (it returns no provider for them).
PI_ONLY_PROVIDERS = ("nvidia",)
PASSTHROUGH = ("ROUTER_MODE", "ROUTER_ENGINE", "ROUTER_CONFIG", "ROUTER_ATTEMPT")
# Optional pool and price files (repo-relative, under config/), e.g. the $0 test pool in config/test-free/.
# They are uploaded with config/ and passed to the plugin as paths inside the sandbox.
# run_config.py removes them, so graded runs always use config/pool.json and config/prices.json.
CONFIG_OVERRIDES = ("ROUTER_POOL", "ROUTER_PRICES")
# Pi's retry waits double from baseDelayMs up to maxAgentDelayMs: 2, 4, 8, 16, 32, 60, 60, 60 s
# (about 4 minutes). Pi's default (3 retries: 2, 4, 8 s) ended a 2026-12-10 local Docker run when
# openrouter.ai connections timed out for longer (experiments/NOTES.md).
PI_SETTINGS = json.dumps({
    "cacheWarming": "off",
    "retry": {"enabled": True, "maxRetries": 8, "baseDelayMs": 2000, "maxAgentDelayMs": 60000},
})
# Where run_config.py mounts the folder made by scripts/prepare_pi_runtime.sh, read-only.
PI_RUNTIME_MOUNT = PurePosixPath("/opt/pi-runtime")


def plugin_setup_command() -> str:
    """Install the plugin's runtime dependencies: copied from the prepared folder when it was made
    from the same package-lock.json, else downloaded with npm ci."""
    prepared = PI_RUNTIME_MOUNT / "plugin"
    return (
        ". ~/.nvm/nvm.sh; "
        f"cd {shlex.quote(str(REMOTE_ROOT / 'plugin'))} && "
        f"if [ -f {prepared}/package-lock.sha256 ] && "
        f"[ \"$(sha256sum package-lock.json | cut -d' ' -f1)\" = \"$(cat {prepared}/package-lock.sha256)\" ]; "
        f"then cp -R {prepared}/node_modules ./node_modules; "
        "else npm ci --omit=dev --ignore-scripts --no-audit --no-fund; fi && "
        "mkdir -p ~/.pi/agent && "
        f"printf '%s\\n' {shlex.quote(PI_SETTINGS)} > ~/.pi/agent/settings.json"
    )


def parse_ready(text: str) -> dict[str, str]:
    """The prepared folder's READY file: lines of key=value (node=v22.x.y, pi=1.8.0)."""
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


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


def remote_config_path(value: str, repo: Path = REPO) -> str:
    """Sandbox path for a repo-relative file under config/; refuses anything else."""
    rel = PurePosixPath(value)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts or rel.parts[0] != "config":
        raise ValueError(f"{value!r}: give a path relative to the repository, under config/")
    if not (repo / rel).is_file():
        raise ValueError(f"{value!r}: no such file in {repo}")
    return str(REMOTE_ROOT / rel)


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

    @staticmethod
    def _parse_model_name_for_connection(model_name: str, *, skip_model_parsing: bool = False) -> tuple[str | None, str]:
        """Split names of Pi providers that LiteLLM (Harbor's parser) calls something else, so Pi gets
        --provider nvidia rather than the whole name as a model id. LiteLLM's name is nvidia_nim."""
        provider, sep, model_id = model_name.partition("/")
        if not skip_model_parsing and sep and provider in PI_ONLY_PROVIDERS:
            return provider, model_id
        return Pi._parse_model_name_for_connection(model_name, skip_model_parsing=skip_model_parsing)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        mode = os.environ.get("ROUTER_MODE")
        if mode not in ("auto", "off"):
            # Refuse to guess: an unlabelled run could be routed when it should be pinned.
            raise ValueError(f"RoutedPi needs ROUTER_MODE=auto or off in the environment (got {mode!r})")
        for k in CONFIG_OVERRIDES:  # fail before any sandbox is built
            if os.environ.get(k):
                remote_config_path(os.environ[k])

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
        await self.exec_as_agent(environment, command=plugin_setup_command())

    async def install(self, environment: BaseEnvironment) -> None:
        result = await environment.exec(f"cat {PI_RUNTIME_MOUNT}/READY 2>/dev/null || true")
        ready = parse_ready(result.stdout or "")
        if not ready:
            await super().install(environment)  # downloads nvm, Node 22 and Pi, as Harbor does
            return
        if self._version and ready.get("pi") != self._version:
            raise ValueError(
                f"{PI_RUNTIME_MOUNT} holds Pi {ready.get('pi')!r} but this run asks for {self._version!r}: "
                "re-run scripts/prepare_pi_runtime.sh"
            )
        # Harbor's adapter runs ". ~/.nvm/nvm.sh" before Pi; the prepared nvm.sh puts its Node and Pi on PATH.
        await self.exec_as_agent(
            environment,
            command=(
                f"set -euo pipefail; mkdir -p ~/.nvm && ln -sfn {PI_RUNTIME_MOUNT}/nvm.sh ~/.nvm/nvm.sh && "
                ". ~/.nvm/nvm.sh && node --version && pi --version"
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
        env = {k: environ[k] for k in PASSTHROUGH if k in environ}
        for k in CONFIG_OVERRIDES:
            if environ.get(k):
                env[k] = remote_config_path(environ[k])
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
