import asyncio
import json
from pathlib import Path

import pytest

from harbor_ext.routed_pi import REMOTE_PLUGIN_ENTRY, RoutedPi, stage_upload, trial_meta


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
