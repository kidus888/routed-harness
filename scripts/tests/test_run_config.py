import json
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.analysis.budget import project_spend
import scripts.run_config as run_config
from scripts.run_config import REPO, build_harbor_cmd, check_credit, check_heldout_guard, preflight_models, tiny_call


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
    assert argv[argv.index("-o") + 1] == "runs/A" and "--override-storage-mb" in argv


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
