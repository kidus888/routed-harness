import asyncio
import json
from pathlib import Path

import pytest

from harbor.agents.installed.pi import Pi

from harbor_ext.routed_pi import PI_RUNTIME_MOUNT, PI_SETTINGS, REMOTE_PLUGIN_ENTRY, REMOTE_ROOT, RoutedPi, plugin_setup_command, remote_config_path, stage_upload, trial_meta


@pytest.fixture
def agent(tmp_path, monkeypatch):
    monkeypatch.setenv("ROUTER_MODE", "auto")
    monkeypatch.setenv("ROUTER_ENGINE", "rules")
    monkeypatch.setenv("ROUTER_CONFIG", "D")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-oai-test")
    logs = tmp_path / "job" / "fabfuel__circuitbreaker-67__K7VdmcX" / "agent"
    logs.mkdir(parents=True)
    return RoutedPi(logs_dir=logs, model_name="anthropic/claude-sonnet-5-5", version="1.8.0")


def test_cli_flags_append_extension(agent):
    assert f"--extension {REMOTE_PLUGIN_ENTRY}" in agent.build_cli_flags()


def test_cli_flags_add_extra_extensions(agent, monkeypatch):
    monkeypatch.setenv("ROUTER_EXTRA_EXTENSIONS", "/x/probe.ts, /y/z.ts")
    flags = agent.build_cli_flags()
    assert "--extension /x/probe.ts" in flags and "--extension /y/z.ts" in flags


def test_model_name_untouched_in_auto_mode(agent):
    assert agent._parse_model_name("anthropic/x") == ("anthropic", "x")


def test_refuses_without_router_mode(tmp_path, monkeypatch):
    monkeypatch.delenv("ROUTER_MODE", raising=False)
    with pytest.raises(ValueError, match="ROUTER_MODE"):
        RoutedPi(logs_dir=tmp_path, model_name="anthropic/x")


def test_trial_meta_from_dir_name():
    m = trial_meta(Path("/j/fabfuel__circuitbreaker-67__K7VdmcX/agent"), {"ROUTER_CONFIG": "A"})
    assert m == {"config": "A", "taskId": "fabfuel__circuitbreaker-67", "trial": "fabfuel__circuitbreaker-67__K7VdmcX", "attempt": "K7VdmcX"}


class FakeEnv:
    default_user = None

    def __init__(self):
        self.calls = []

    async def exec(self, command, user=None, env=None, cwd=None, timeout_sec=None):
        self.calls.append({"command": command, "env": env, "user": user})

        class R:
            return_code = 0
            stdout = ""
            stderr = ""

        return R()


def test_exec_env_merges_router_vars_and_both_keys_only_for_pi_run(agent):
    env = FakeEnv()
    asyncio.run(agent.exec_as_agent(env, "echo install"))
    asyncio.run(agent.exec_as_agent(env, "x | pi --print --mode json", env={"ANTHROPIC_API_KEY": "sk-ant-test"}))
    assert env.calls[0]["env"] is None  # install commands get no keys
    run_env = env.calls[1]["env"]
    assert run_env["OPENAI_API_KEY"] == "sk-oai-test" and run_env["ANTHROPIC_API_KEY"] == "sk-ant-test"
    assert run_env["ROUTER_MODE"] == "auto" and run_env["ROUTER_ENGINE"] == "rules"
    assert run_env["ROUTER_TRACE_DIR"].endswith("/agent/router")
    assert json.loads(run_env["ROUTER_RUN_META"])["taskId"] == "fabfuel__circuitbreaker-67"


def test_exec_env_passes_openrouter_key_and_never_daytona(tmp_path, monkeypatch):
    monkeypatch.setenv("ROUTER_MODE", "off")
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("DAYTONA_API_KEY", "dtn-test")
    logs = tmp_path / "job" / "t__X" / "agent"
    logs.mkdir(parents=True)
    agent = RoutedPi(logs_dir=logs, model_name="openrouter/anthropic/claude-sonnet-5.5", version="1.8.0")
    assert agent._parse_model_name("openrouter/anthropic/claude-sonnet-5.5") == ("openrouter", "anthropic/claude-sonnet-5.5")
    env = FakeEnv()
    asyncio.run(agent.exec_as_agent(env, "x | pi --print --mode json"))
    run_env = env.calls[0]["env"]
    assert run_env["OPENROUTER_API_KEY"] == "sk-or-test"
    assert "DAYTONA_API_KEY" not in run_env and "ANTHROPIC_API_KEY" not in run_env


def test_stage_upload_has_plugin_policy_config_and_no_node_modules(tmp_path):
    d = stage_upload(tmp_path / "s")
    assert (d / "plugin/src/index.ts").is_file()
    assert (d / "plugin/package-lock.json").is_file()
    assert (d / "policy/policy.yaml").is_file() and (d / "config/pool.json").is_file()
    assert not (d / "plugin/node_modules").exists() and not (d / "plugin/test").exists()


def test_config_overrides_map_to_sandbox_paths(agent, monkeypatch):
    monkeypatch.setenv("ROUTER_POOL", "config/test-free/pool.json")
    monkeypatch.setenv("ROUTER_PRICES", "config/test-free/prices.json")
    env = agent.router_env()
    assert env["ROUTER_POOL"] == str(REMOTE_ROOT / "config/test-free/pool.json")
    assert env["ROUTER_PRICES"] == str(REMOTE_ROOT / "config/test-free/prices.json")


def test_no_override_means_plugin_default_config(agent, monkeypatch):
    monkeypatch.delenv("ROUTER_POOL", raising=False)
    monkeypatch.delenv("ROUTER_PRICES", raising=False)
    env = agent.router_env()
    assert "ROUTER_POOL" not in env and "ROUTER_PRICES" not in env


@pytest.mark.parametrize("bad", ["/etc/passwd", "config/../.env", "policy/policy.yaml", "config/nope.json", ".env"])
def test_config_override_refuses_paths_outside_config(bad):
    with pytest.raises(ValueError):
        remote_config_path(bad)


def test_bad_override_fails_at_agent_creation(tmp_path, monkeypatch):
    monkeypatch.setenv("ROUTER_MODE", "auto")
    monkeypatch.setenv("ROUTER_POOL", "../outside.json")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    with pytest.raises(ValueError, match="under config/"):
        RoutedPi(logs_dir=tmp_path, model_name="openrouter/anthropic/claude-sonnet-5.5", version="1.8.0")


# ---------- prepared Node + Pi folder (local Docker runs, scripts/prepare_pi_runtime.sh) ----------
class RuntimeEnv(FakeEnv):
    def __init__(self, ready: str):
        super().__init__()
        self.ready = ready

    async def exec(self, command, user=None, env=None, cwd=None, timeout_sec=None):
        r = await super().exec(command, user=user, env=env, cwd=cwd, timeout_sec=timeout_sec)
        r.stdout = self.ready if "READY" in command else ""
        return r


def test_install_uses_prepared_runtime_instead_of_downloading(agent, monkeypatch):
    monkeypatch.setattr(Pi, "install", lambda self, environment: pytest.fail("downloaded Node and Pi"))
    env = RuntimeEnv("node=v22.21.1\npi=1.8.0\n")
    asyncio.run(agent.install(env))
    commands = " ".join(c["command"] for c in env.calls)
    assert f"ln -sfn {PI_RUNTIME_MOUNT}/nvm.sh ~/.nvm/nvm.sh" in commands and "pi --version" in commands


def test_install_downloads_as_harbor_does_without_prepared_runtime(agent, monkeypatch):
    called = []

    async def harbor_install(self, environment):
        called.append(True)

    monkeypatch.setattr(Pi, "install", harbor_install)
    asyncio.run(agent.install(RuntimeEnv("")))
    assert called == [True]


def test_install_refuses_prepared_runtime_with_another_pi_version(agent):
    with pytest.raises(ValueError, match="prepare_pi_runtime"):
        asyncio.run(agent.install(RuntimeEnv("node=v22.21.1\npi=1.7.0\n")))


def test_plugin_setup_reuses_prepared_dependencies_only_for_the_same_lock_file():
    cmd = plugin_setup_command()
    assert f"{PI_RUNTIME_MOUNT}/plugin/package-lock.sha256" in cmd
    assert f"cp -R {PI_RUNTIME_MOUNT}/plugin/node_modules" in cmd
    assert "npm ci --omit=dev --ignore-scripts" in cmd  # fallback when the lock file differs


def test_pi_settings_keep_cache_warming_off_and_retry_for_about_four_minutes():
    settings = json.loads(PI_SETTINGS)
    assert settings["cacheWarming"] == "off"
    retry = settings["retry"]
    assert retry["enabled"] is True and retry["maxRetries"] == 8
    waits = [min(retry["baseDelayMs"] * 2 ** i, retry["maxAgentDelayMs"]) for i in range(retry["maxRetries"])]
    assert waits == [2000, 4000, 8000, 16000, 32000, 60000, 60000, 60000]


def test_plugin_setup_writes_the_pi_settings():
    import shlex
    assert shlex.quote(PI_SETTINGS) in plugin_setup_command()


def test_exec_env_passes_nvidia_key_for_an_nvidia_pool(tmp_path, monkeypatch):
    monkeypatch.setenv("ROUTER_MODE", "auto")
    for k in ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-test")
    monkeypatch.setenv("DAYTONA_API_KEY", "dtn-test")
    logs = tmp_path / "job" / "t__X" / "agent"
    logs.mkdir(parents=True)
    agent = RoutedPi(logs_dir=logs, model_name="nvidia/moonshotai/kimi-k3.1-pro", version="1.8.0")
    assert agent._parse_model_name("nvidia/moonshotai/kimi-k3.1-pro") == ("nvidia", "moonshotai/kimi-k3.1-pro")
    env = FakeEnv()
    asyncio.run(agent.exec_as_agent(env, "x | pi --print --mode json"))
    run_env = env.calls[0]["env"]
    assert run_env["NVIDIA_API_KEY"] == "nvapi-test"
    assert "DAYTONA_API_KEY" not in run_env
