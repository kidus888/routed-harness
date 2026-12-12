import json
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.analysis.budget import paid_usd, pool_is_free, project_spend
import scripts.run_config as run_config
from harbor_ext.routed_pi import PI_RUNTIME_MOUNT
from scripts.run_config import REPO, BUSY, billing_failure, refusal_code, build_harbor_cmd, check_credit, check_daytona, check_docker, check_heldout_guard, graded_environ, preflight_models, tiny_call


@pytest.fixture
def tasks(tmp_path):
    p = tmp_path / "tuning.txt"
    p.write_text("fabfuel__circuitbreaker-67\n# comment\nowner__repo-12\n")
    return p


def test_cmd_A_sets_mode_off_and_pinned_model(tasks):
    argv, env = build_harbor_cmd("A", tasks, 1, "t1")
    pool = json.loads((REPO / "config/pool.json").read_text())
    pinned = next(t for t in pool["tiers"] if t["name"] == pool["pinned"])
    assert argv[argv.index("-m") + 1] == f"{pinned['provider']}/{pinned['modelId']}"
    assert env["ROUTER_MODE"] == "off" and env["ROUTER_CONFIG"] == "A"
    assert argv.count("-i") == 2 and "*fabfuel__circuitbreaker-67" in argv
    assert argv[argv.index("-o") + 1] == "runs/A"


def test_cmd_runs_on_local_docker_by_default(tasks):
    argv, _ = build_harbor_cmd("A", tasks, 1, "t1")
    assert argv[argv.index("-e") + 1] == "docker"


def test_cmd_docker_settings(tasks):
    argv, _ = build_harbor_cmd("A", tasks, 1, "t1", environment="docker")
    assert argv[argv.index("-e") + 1] == "docker"
    assert argv[argv.index("-n") + 1] == "1"
    assert argv[argv.index("--override-memory-mb") + 1] == "4096"
    assert argv[argv.index("--agent-setup-timeout-multiplier") + 1] == "3"
    assert "--no-delete" in argv  # keep each task's image: the next run of the task downloads nothing
    mounts = json.loads(argv[argv.index("--mounts") + 1])
    assert mounts == [{"type": "bind", "source": str(run_config.PI_RUNTIME_DIR), "target": str(PI_RUNTIME_MOUNT),
                       "read_only": True, "bind": {"create_host_path": False}}]


def test_cmd_docker_mounts_pass_harbors_own_validation(tasks):
    from harbor.models.trial.config import EnvironmentConfig
    argv, _ = build_harbor_cmd("A", tasks, 1, "t1", environment="docker")
    EnvironmentConfig(type="docker", mounts=json.loads(argv[argv.index("--mounts") + 1]))
    assert "--override-storage-mb" not in argv


def test_cmd_daytona_runs_four_at_a_time_with_4gb_like_docker(tasks):
    argv, _ = build_harbor_cmd("A", tasks, 1, "t1", environment="daytona")
    assert argv[argv.index("-e") + 1] == "daytona"
    assert argv[argv.index("-n") + 1] == "4"
    assert argv[argv.index("--override-storage-mb") + 1] == "10240"
    assert argv[argv.index("--override-memory-mb") + 1] == "4096"
    assert "--agent-setup-timeout-multiplier" not in argv
    assert "--no-delete" not in argv and "--mounts" not in argv


def test_cmd_concurrency_can_be_set(tasks):
    argv, _ = build_harbor_cmd("A", tasks, 1, "t1", environment="docker", concurrency=2)
    assert argv[argv.index("-n") + 1] == "2"


def test_cmd_appends_extra_instruction_files(tasks, tmp_path):
    note = tmp_path / "note.md"
    argv, _ = build_harbor_cmd("D", tasks, 1, "t1", extra_instruction_paths=[note])
    i = argv.index("--extra-instruction-path")
    assert argv[i + 1] == str(note)
    assert "--extra-instruction-path" not in build_harbor_cmd("D", tasks, 1, "t1")[0]


def test_cmd_F_runs_A_model_in_mini_swe_agent_without_the_plugin(tasks):
    argv, env = build_harbor_cmd("F", tasks, 1, "t1")
    assert argv[argv.index("-a") + 1] == "mini-swe-agent"
    assert argv[argv.index("-m") + 1] == "openai/nvidia/nemotron-3-ultra-550b-a55b"
    assert "version=1.8.0" not in argv
    mounts = json.loads(argv[argv.index("--mounts") + 1])
    assert {m["target"] for m in mounts} == {"/root/.cache/uv", "/usr/local/bin/uv"}
    assert "UV_PYTHON_CACHE_DIR=/root/.cache/uv/python-archives" in argv
    assert env["OPENAI_BASE_URL"] == "https://integrate.api.nvidia.com/v1"
    assert "OPENAI_API_KEY" not in env and "ROUTER_MODE" not in env


def test_cmd_refuses_unknown_environment(tasks):
    with pytest.raises(ValueError):
        build_harbor_cmd("A", tasks, 1, "t1", environment="modal")


GB = 1024 ** 3


def _run(codes):
    return lambda argv, **kw: subprocess.CompletedProcess(argv, codes.get(" ".join(argv[1:]), 0))


@pytest.fixture
def runtime(tmp_path):
    (tmp_path / "READY").write_text("node=v22.21.1\npi=1.8.0\n")
    return tmp_path


def test_docker_check_passes_when_ready(runtime):
    assert check_docker(which=lambda _: "/usr/bin/docker", run=_run({}), free_bytes=lambda: 60 * GB, runtime=runtime) == []


def test_docker_check_refuses_when_docker_missing(runtime):
    errs = check_docker(which=lambda _: None, run=_run({}), free_bytes=lambda: 60 * GB, runtime=runtime)
    assert len(errs) == 1 and "not installed" in errs[0]


def test_docker_check_refuses_unreachable_service_missing_compose_and_low_disk(runtime):
    errs = check_docker(which=lambda _: "/usr/bin/docker", run=_run({"info": 1, "compose version": 1}),
                        free_bytes=lambda: 7 * GB, runtime=runtime)
    assert len(errs) == 3
    assert "Docker service" in errs[0] and "docker compose" in errs[1] and "7 GB free" in errs[2]


def test_docker_check_accepts_a_disk_already_holding_the_task_images(runtime):
    # Once the images are prefetched a run needs only a few GB more; 20 GB free is enough.
    assert check_docker(which=lambda _: "/usr/bin/docker", run=_run({}), free_bytes=lambda: 20 * GB, runtime=runtime) == []


def test_docker_check_refuses_until_node_and_pi_are_prepared(tmp_path):
    errs = check_docker(which=lambda _: "/usr/bin/docker", run=_run({}), free_bytes=lambda: 60 * GB, runtime=tmp_path)
    assert len(errs) == 1 and "scripts/prepare_pi_runtime.sh" in errs[0]


def test_cmd_B_uses_cheapest_and_D_routes_from_A(tasks):
    pool = json.loads((REPO / "config/pool.json").read_text())
    argv_b, env_b = build_harbor_cmd("B", tasks, 1, "t1")
    assert argv_b[argv_b.index("-m") + 1] == f"{pool['tiers'][0]['provider']}/{pool['tiers'][0]['modelId']}"
    argv_d, env_d = build_harbor_cmd("D", tasks, 3, "t1")
    argv_a, _ = build_harbor_cmd("A", tasks, 1, "t1")
    assert argv_d[argv_d.index("-m") + 1] == argv_a[argv_a.index("-m") + 1]
    assert env_d["ROUTER_MODE"] == "auto" and env_d["ROUTER_ENGINE"] == "rules"
    assert argv_d[argv_d.index("-k") + 1] == "3"


def test_preflight_refuses_when_a_pool_model_fails():
    tiers = [{"provider": "openai", "modelId": "m1"}, {"provider": "anthropic", "modelId": "m2"}]
    fake = lambda p, m, env: (p == "openai", "credit balance is too low")
    errs = preflight_models(tiers, {}, call=fake)
    assert errs == ["anthropic/m2: credit balance is too low"]


def test_cmd_A_passes_openrouter_model_whole(tasks):
    # -m openrouter/anthropic/claude-sonnet-5.5: Harbor splits off the provider and keeps the rest.
    argv, _ = build_harbor_cmd("A", tasks, 1, "t1")
    model = argv[argv.index("-m") + 1]
    provider, _, model_id = model.partition("/")
    pool = json.loads((REPO / "config/pool.json").read_text())
    pinned = next(t for t in pool["tiers"] if t["name"] == pool["pinned"])
    assert (provider, model_id) == (pinned["provider"], pinned["modelId"])


@pytest.mark.parametrize("code,body,ok,why", [
    (402, '{"error":{"code":402,"message":"Insufficient credits"}}', False, "Insufficient credits"),
    (200, '{"error":{"code":502,"message":"upstream error"}}', False, "upstream error"),
    (200, '{"id":"x","choices":[]}', False, "no choices"),
    (200, '{"id":"x","choices":[{"message":{"content":"hi"}}]}', True, ""),
])
def test_preflight_openrouter_checks_status_and_body(monkeypatch, code, body, ok, why):
    sent = {}

    def fake_post(url, headers, payload):
        sent.update(url=url, headers=headers, payload=payload)
        return code, body

    monkeypatch.setattr(run_config, "_post", fake_post)
    got_ok, err = tiny_call("openrouter", "anthropic/claude-sonnet-5.5", {"OPENROUTER_API_KEY": "sk-or-test"})
    assert got_ok is ok and why in err
    assert sent["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert sent["headers"]["authorization"] == "Bearer sk-or-test"
    assert sent["payload"]["model"] == "anthropic/claude-sonnet-5.5"


# ---------- held-out guard, on a temporary git repo ----------
def sh(repo, *cmd):
    subprocess.run(cmd, cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    for d in ("plugin", "policy", "config", "harbor_ext"):
        (r / d).mkdir(parents=True)
        (r / d / "f.txt").write_text("v1")
    sh(r, "git", "init", "-q")
    sh(r, "git", "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    sh(r, "git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
    return r


def commit(r, msg):
    sh(r, "git", "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    sh(r, "git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", msg)


def test_guard_errors_when_tag_missing(repo):
    assert "does not exist" in check_heldout_guard(repo)[0]


def test_guard_errors_when_heldout_not_after_tag(repo):
    (repo / "HELDOUT.md").write_text("ids")
    commit(repo, "heldout before tag")
    sh(repo, "git", "tag", "frozen-v1")
    assert any("not committed after" in e for e in check_heldout_guard(repo))


def test_guard_errors_when_plugin_differs_from_tag(repo):
    sh(repo, "git", "tag", "frozen-v1")
    (repo / "HELDOUT.md").write_text("ids")
    commit(repo, "heldout")
    (repo / "plugin" / "f.txt").write_text("v2")
    assert any("plugin/f.txt" in e for e in check_heldout_guard(repo))


def test_guard_ok_on_clean_tagged_repo_with_heldout_after_tag(repo):
    sh(repo, "git", "tag", "frozen-v1")
    (repo / "HELDOUT.md").write_text("ids")
    commit(repo, "heldout")
    assert check_heldout_guard(repo) == []


# ---------- budget ----------
def write_trial(runs, config, name, cost):
    t = runs / config / "job" / name
    (t / "agent" / "router").mkdir(parents=True)
    (t / "result.json").write_text(json.dumps({"agent_result": {"cost_usd": None}}))
    (t / "agent" / "router" / "receipt.json").write_text(json.dumps({"usd": {"total": cost}}))
    (t / "agent" / "router" / "loaded.json").write_text(json.dumps({"runMeta": {"config": config}}))


def test_budget_refuses_a_plan_that_projects_over_the_cap(tmp_path):
    spent, projected, ok = project_spend([("A", 100)], tmp_path / "none", {"A": 0.5}, cap=45)
    assert (spent, ok) == (0, False) and projected == pytest.approx(65.0)


def test_budget_uses_measured_cost_per_task_when_runs_exist(tmp_path):
    runs = tmp_path / "runs"
    write_trial(runs, "A", "t1__x", 0.2)
    write_trial(runs, "A", "t2__y", 0.4)
    spent, projected, ok = project_spend([("A", 10)], runs, {"A": 5.0})
    assert spent == pytest.approx(0.6)
    assert projected == pytest.approx(0.6 + 10 * 0.3 * 1.3)
    assert ok


def test_budget_routed_without_data_is_mean_of_A_and_B(tmp_path):
    _, projected, _ = project_spend([("D", 10)], tmp_path / "none", {"A": 0.4, "B": 0.1})
    assert projected == pytest.approx(10 * 0.25 * 1.3)


OR_TIERS = [{"provider": "openrouter", "modelId": "openai/gpt-6-luna"}, {"provider": "openrouter", "modelId": "anthropic/claude-sonnet-5.5"}]


@pytest.mark.parametrize("left,why,batch,refused", [
    (0.0, "", 3.0, "balance $0.00 is below"),          # empty account: refused even though test calls passed
    (2.0, "", 3.0, "balance $2.00 is below"),
    (10.0, "", 3.0, None),
    (None, "HTTP 401: no key", 3.0, "cannot read the OpenRouter balance"),
    (0.0, "", 0.0, "below"),                           # unknown batch cost still needs some credit
])
def test_credit_check_for_openrouter_pool(left, why, batch, refused):
    errs = check_credit(OR_TIERS, {}, batch, credit=lambda env: (left, why))
    assert (errs == []) if refused is None else (len(errs) == 1 and refused in errs[0])


def test_credit_check_skipped_without_openrouter():
    def boom(env):
        raise AssertionError("must not query OpenRouter")
    assert check_credit([{"provider": "anthropic", "modelId": "m"}], {}, 5.0, credit=boom) == []


def test_graded_runs_drop_pool_and_price_overrides():
    env = graded_environ({"ROUTER_POOL": "config/test-free/pool.json", "ROUTER_PRICES": "x", "PATH": "/bin", "ROUTER_MODE": "off"})
    assert env == {"PATH": "/bin", "ROUTER_MODE": "off"}


@pytest.mark.parametrize("provider,url,key", [
    ("nvidia", "https://integrate.api.nvidia.com/v1/chat/completions", "NVIDIA_API_KEY"),
    ("groq", "https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY"),
])
@pytest.mark.parametrize("code,body,ok,why", [
    (401, '{"error":"Unauthorized"}', False, "Unauthorized"),
    (200, '{"id":"x","choices":[]}', False, "no choices"),
    (200, '{"id":"x","choices":[{"message":{"content":"hi"}}]}', True, ""),
])
def test_preflight_openai_compatible_providers(monkeypatch, provider, url, key, code, body, ok, why):
    sent = {}

    def fake_post(u, headers, payload):
        sent.update(url=u, headers=headers, payload=payload)
        return code, body

    monkeypatch.setattr(run_config, "_post", fake_post)
    got_ok, err = tiny_call(provider, "some/model", {key: "k-test"})
    assert got_ok is ok and why in err
    assert sent["url"] == url and sent["headers"]["authorization"] == "Bearer k-test"
    assert sent["payload"]["model"] == "some/model"



# ---------- money actually paid: free providers ----------
def test_paid_cost_leaves_out_free_providers_and_free_models():
    receipt = {"usd": {"total": 0.7}, "modelMix": [
        {"model": "nvidia/nvidia/nemotron-3-ultra-550b-a55b", "usd": 0.39},
        {"model": "openrouter/nvidia/nemotron-3.5-lightning:free", "usd": 0.01},
        {"model": "openrouter/anthropic/claude-sonnet-5.5", "usd": 0.3}]}
    assert paid_usd(receipt) == pytest.approx(0.3)
    assert paid_usd({"usd": {"total": 0.5}}) == pytest.approx(0.5)  # no per-model mix: count it all


def test_pool_is_free_only_when_every_tier_is():
    assert pool_is_free([{"provider": "nvidia", "modelId": "poolside/laguna-xs-2.1"},
                         {"provider": "nvidia", "modelId": "nvidia/nemotron-3-ultra-550b-a55b"}])
    assert not pool_is_free([{"provider": "nvidia", "modelId": "x"}, {"provider": "openrouter", "modelId": "openai/gpt-6-luna"}])


def test_budget_counts_nothing_for_runs_on_free_models(tmp_path):
    runs = tmp_path / "runs"
    write_trial(runs, "D", "t1__x", 0.4)
    receipt = runs / "D" / "job" / "t1__x" / "agent" / "router" / "receipt.json"
    receipt.write_text(json.dumps({"usd": {"total": 0.4}, "modelMix": [{"model": "nvidia/poolside/laguna-xs-2.1", "usd": 0.4}]}))
    spent, _, _ = project_spend([], runs, {})
    assert spent == 0


# ---------- Daytona: never run when it asks for credit ----------
@pytest.mark.parametrize("code,body,refused", [
    (200, '{"items": [], "nextCursor": null}', False),
    (401, '{"message":"Invalid credentials"}', True),
    (403, '{"message":"Organization is suspended: Depleted credits"}', True),
    (0, "timed out", True),
])
def test_daytona_check(code, body, refused):
    errors = check_daytona({"DAYTONA_API_KEY": "dtn-test"}, get=lambda url, key: (code, body))
    assert bool(errors) is refused


def test_daytona_check_refuses_without_a_key():
    assert check_daytona({}, get=lambda url, key: (200, "{}"))


@pytest.mark.parametrize("message,billing", [
    ("Failed to create sandbox: Organization is suspended: Depleted credits", True),
    ("Failed to create sandbox: Insufficient credits. Please top up your wallet", True),
    ("Payment required", True),
    ("Sandbox build failed for environment 'x': entered error state", False),
    ("Environment start timed out after 1800.0 seconds", False),
])
def test_billing_failure_recognises_daytona_credit_errors(tmp_path, message, billing):
    t = tmp_path / "job" / "owner__repo-1__abc"
    t.mkdir(parents=True)
    (t / "result.json").write_text(json.dumps({"exception_info": {"exception_type": "DaytonaError", "exception_message": message}}))
    found = billing_failure(tmp_path / "job")
    assert bool(found) is billing and (not billing or "owner__repo-1__abc" in found)


def test_billing_failure_ignores_trials_without_exceptions(tmp_path):
    t = tmp_path / "job" / "owner__repo-1__abc"
    t.mkdir(parents=True)
    (t / "result.json").write_text(json.dumps({"exception_info": None, "verifier_result": {"rewards": {"reward": 0}}}))
    assert billing_failure(tmp_path / "job") is None
    assert billing_failure(tmp_path / "missing") is None


def test_watched_run_stops_the_batch_when_daytona_asks_for_credit(tmp_path):
    import sys, time
    job = tmp_path / "job"
    t = job / "owner__repo-1__abc"
    t.mkdir(parents=True)
    (t / "result.json").write_text(json.dumps({"exception_info": {"exception_type": "DaytonaError",
                                                                  "exception_message": "Organization is suspended: Depleted credits"}}))
    start = time.monotonic()
    code = run_config.run_watched([sys.executable, "-c", "import time; time.sleep(60)"], {}, job, poll_s=0.2)
    assert code == 3 and time.monotonic() - start < 30


def test_watched_run_returns_harbors_exit_code(tmp_path):
    import sys
    assert run_config.run_watched([sys.executable, "-c", "raise SystemExit(5)"], {}, tmp_path / "job", poll_s=0.2) == 5


def test_refusal_code_busy_model_api_is_exit_4():
    assert refusal_code(['preflight: nvidia/nvidia/nemotron-3-ultra-550b-a55b: {"status":429,"title":"Too Many Requests"}']) == BUSY == 4
    assert refusal_code(["preflight: nvidia/x: Service Unavailable", "preflight: nvidia/y: timed out"]) == 4


def test_refusal_code_anything_else_is_exit_2():
    assert refusal_code(['preflight: nvidia/x: {"status":401,"title":"Unauthorized"}']) == 2
    assert refusal_code(['preflight: nvidia/x: {"status":429}', "budget: projected $50.00 exceeds the cap"]) == 2
    assert refusal_code(["docker: not reachable"]) == 2


def test_post_turns_a_read_timeout_into_an_error_not_a_crash(monkeypatch):
    def slow(*a, **k):
        raise TimeoutError("The read operation timed out")
    monkeypatch.setattr(run_config.urllib.request, "urlopen", slow)
    assert run_config._post("https://example.invalid", {}, {}) == (0, "timed out: The read operation timed out")
