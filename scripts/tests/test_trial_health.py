import json
from pathlib import Path

import pytest

from scripts.analysis.budget import trial_costs
from scripts.analysis.trial_health import check_trial, find_trials, rerun_tasks


def make_trial(root: Path, name: str, *, reward=None, exception=None, pi_events=(), cost=None, config="D") -> Path:
    t = root / "job" / name
    (t / "agent" / "router").mkdir(parents=True)
    (t / "trial.log").write_text("")
    (t / "result.json").write_text(json.dumps({"exception_info": {"exception_type": exception} if exception else None}))
    if reward is not None:
        (t / "verifier").mkdir()
        (t / "verifier" / "reward.txt").write_text(str(reward))
    (t / "agent" / "pi.txt").write_text("".join(json.dumps(e) + "\n" for e in pi_events))
    if cost is not None:
        (t / "agent" / "router" / "receipt.json").write_text(json.dumps({"usd": {"total": cost}}))
        (t / "agent" / "router" / "loaded.json").write_text(json.dumps({"runMeta": {"config": config}}))
    return t


NETWORK_GIVE_UP = [
    {"type": "auto_retry_start", "attempt": 1, "maxAttempts": 3, "errorMessage": "terminated: read ECONNRESET"},
    {"type": "auto_retry_end", "success": False, "attempt": 3,
     "finalError": "Request timed out.: Connect Timeout Error (attempted address: openrouter.ai:443, timeout: 10000ms) (UND_ERR_CONNECT_TIMEOUT)"},
    {"type": "agent_settled"},
]


def test_a_solved_run_is_valid(tmp_path):
    h = check_trial(make_trial(tmp_path, "owner__repo-1__aaa", reward=1, pi_events=[{"type": "agent_settled"}]))
    assert h.valid and h.reward == 1.0 and h.task == "owner__repo-1" and h.reason is None


def test_an_unsolved_run_with_a_recovered_network_blip_is_valid(tmp_path):
    events = [{"type": "auto_retry_start", "errorMessage": "terminated: read ECONNRESET"},
              {"type": "auto_retry_end", "success": True, "attempt": 2}]
    assert check_trial(make_trial(tmp_path, "owner__repo-1__aaa", reward=0, pi_events=events)).valid


def test_a_run_pi_ended_because_the_provider_was_unreachable_is_invalid(tmp_path):
    h = check_trial(make_trial(tmp_path, "owner__repo-1__aaa", reward=0, pi_events=NETWORK_GIVE_UP))
    assert not h.valid and h.reason.startswith("network: ") and "Connect Timeout" in h.reason


def test_a_final_network_error_without_retries_is_invalid(tmp_path):
    events = [{"type": "agent_end", "messages": [{"role": "assistant", "stopReason": "error", "errorMessage": "fetch failed"}]}]
    assert not check_trial(make_trial(tmp_path, "owner__repo-1__aaa", reward=0, pi_events=events)).valid


def _final_error(message):
    return [{"type": "message_end", "message": {"role": "assistant", "stopReason": "error", "errorMessage": message}},
            {"type": "agent_end", "willRetry": False,
             "messages": [{"role": "assistant", "stopReason": "error", "errorMessage": message}]}]


@pytest.mark.parametrize("message", [
    "You have no credits remaining. Add credits to continue using the API at https://platform.openai.com/settings/organization/billing/.",
    '400 {"type":"error","error":{"type":"invalid_request_error","message":"Your credit balance is too low to access the Anthropic API."}}',
    '402 {"error":{"code":402,"message":"Insufficient credits"}}',
    "401 Invalid API key",
])
def test_a_run_refused_for_credit_or_key_is_invalid(tmp_path, message):
    h = check_trial(make_trial(tmp_path, "owner__repo-1__aaa", reward=0, pi_events=_final_error(message)))
    assert not h.valid and h.reason.startswith("account: ")


def test_a_request_the_provider_never_answered_is_invalid(tmp_path):
    h = check_trial(make_trial(tmp_path, "owner__repo-1__aaa", reward=0, pi_events=_final_error("The operation was aborted")))
    assert not h.valid and h.reason.startswith("no reply: ")


def test_a_run_ended_by_a_rate_limit_is_invalid_even_when_pi_reports_only_retry_cancelled(tmp_path):
    limit = ('429: {"message":"Rate limit exceeded: free-models-per-day. Add 10 credits to unlock 1000 free '
             'model requests per day"}')
    events = [*_final_error(limit)[1:],
              {"type": "auto_retry_start", "attempt": 1, "maxAttempts": 8, "errorMessage": limit},
              {"type": "auto_retry_start", "attempt": 2, "maxAttempts": 8, "errorMessage": limit},
              {"type": "auto_retry_end", "success": False, "attempt": 2, "finalError": "Retry cancelled"}]
    h = check_trial(make_trial(tmp_path, "owner__repo-1__aaa", reward=0, pi_events=events))
    assert not h.valid and h.reason.startswith("rate limit: 429")


def test_a_rate_limit_pi_recovered_from_stays_valid(tmp_path):
    events = [{"type": "auto_retry_start", "attempt": 1, "errorMessage": "429 Too Many Requests"},
              {"type": "auto_retry_end", "success": True, "attempt": 2}]
    assert check_trial(make_trial(tmp_path, "owner__repo-1__aaa", reward=0, pi_events=events)).valid


def test_the_turn_cap_abort_is_not_a_failure(tmp_path):
    events = [{"type": "agent_end", "messages": [{"role": "assistant", "stopReason": "aborted"}]}]
    assert check_trial(make_trial(tmp_path, "owner__repo-1__aaa", reward=0, pi_events=events)).valid


def test_a_provider_refusal_that_is_not_an_infrastructure_error_stays_valid(tmp_path):
    events = [{"type": "auto_retry_end", "success": False, "finalError": "400 invalid tool schema"}]
    assert check_trial(make_trial(tmp_path, "owner__repo-1__aaa", reward=0, pi_events=events)).valid


def test_a_harbor_exception_is_invalid(tmp_path):
    h = check_trial(make_trial(tmp_path, "owner__repo-1__aaa", exception="AgentSetupTimeoutError"))
    assert not h.valid and h.reason == "harbor: AgentSetupTimeoutError" and h.reward is None


def test_find_trials_skips_job_level_results_and_rerun_lists_each_task_once(tmp_path):
    make_trial(tmp_path, "owner__repo-1__aaa", reward=0, pi_events=NETWORK_GIVE_UP)
    make_trial(tmp_path, "owner__repo-1__bbb", reward=0, pi_events=NETWORK_GIVE_UP)
    make_trial(tmp_path, "owner__repo-2__ccc", reward=1)
    (tmp_path / "job" / "result.json").write_text("{}")
    trials = find_trials([tmp_path])
    assert [t.name for t in trials] == ["owner__repo-1__aaa", "owner__repo-1__bbb", "owner__repo-2__ccc"]
    assert rerun_tasks([check_trial(t) for t in trials]) == ["owner__repo-1"]


def test_budget_counts_invalid_runs_as_spent_but_not_in_cost_per_task(tmp_path):
    make_trial(tmp_path, "owner__repo-1__aaa", reward=0, pi_events=NETWORK_GIVE_UP, cost=0.01)
    make_trial(tmp_path, "owner__repo-2__bbb", reward=1, cost=0.30)
    assert sorted(trial_costs(tmp_path)["D"]) == [0.01, 0.30]
    assert trial_costs(tmp_path, valid_only=True)["D"] == [0.30]


@pytest.mark.parametrize("name,valid", [
    ("free-routed-D-sqlmetadata-553", True),          # Daytona, solved
    ("free-routed-D-docker-sqlmetadata-553", False),  # AgentSetupTimeoutError
    ("free-routed-D-docker3-sqlmetadata-553", False), # Pi gave up on openrouter.ai connect timeouts
    ("pi-sonnet-5-5-circuitbreaker-67", False),       # "credit balance is too low" on the first call
    ("free-nemotron-circuitbreaker-67", False),       # no reply for 182 s, "The operation was aborted"
    ("free-lightning-circuitbreaker-67", True),       # ran to the turn cap, unsolved
    ("free-routed-D-daytona2-sqlmetadata-553", False),# OpenRouter's free-models-per-day limit, then "Retry cancelled"
    ("free-routed-D-docker4-sqlmetadata-553", True),  # solved in local Docker
    ("nvidia-routed-D-sqlmetadata-553", False),       # NVIDIA free API: 8 retries of "503 Overloaded" (queue wait)
])
def test_real_smoke_runs(name, valid):
    job = Path(__file__).resolve().parents[2] / "runs" / "smoke" / name
    if not job.is_dir():
        pytest.skip(f"{job} not present")
    [trial] = find_trials([job])
    assert check_trial(trial).valid is valid


@pytest.mark.parametrize("message", [
    '503: {"message":"router policy class \\"default\\" queue max_wait_ms limit reached (current=15001, limit=15000)","type":"Overloaded","code":503}',
    "502 Bad Gateway",
    "503 Service Unavailable",
    '529 {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}',
])
def test_a_run_ended_by_an_overloaded_provider_is_invalid(tmp_path, message):
    h = check_trial(make_trial(tmp_path, "owner__repo-1__aaa", reward=0, pi_events=_final_error(message)))
    assert not h.valid and h.reason.startswith("overloaded: ")


def make_f_trial(root: Path, name: str, *, reward=0, exit_status=None, trajectory=True) -> Path:
    t = root / "fjob" / name
    (t / "agent").mkdir(parents=True)
    (t / "trial.log").write_text("")
    (t / "result.json").write_text(json.dumps({"exception_info": None}))
    (t / "verifier").mkdir()
    (t / "verifier" / "reward.txt").write_text(str(reward))
    (t / "agent" / "mini-swe-agent.txt").write_text("log")
    if trajectory:
        (t / "agent" / "mini-swe-agent.trajectory.json").write_text(
            json.dumps({"info": {"exit_status": exit_status, "submission": ""}, "messages": []}))
    return t


@pytest.mark.parametrize("status", ["Submitted", "LimitsExceeded"])
def test_an_f_run_the_agent_finished_is_valid(tmp_path, status):
    assert check_trial(make_f_trial(tmp_path, "t__a", exit_status=status)).valid


@pytest.mark.parametrize("status,kind", [("RateLimitError", "rate limit"), ("APIConnectionError", "network"),
                                         ("ServiceUnavailableError", "overloaded")])
def test_an_f_run_ended_by_an_api_error_is_invalid(tmp_path, status, kind):
    h = check_trial(make_f_trial(tmp_path, "t__b", exit_status=status))
    assert not h.valid and h.reason.startswith(kind)


def test_an_f_run_without_a_trajectory_is_invalid(tmp_path):
    h = check_trial(make_f_trial(tmp_path, "t__c", trajectory=False))
    assert not h.valid and "no mini-swe-agent trajectory" in h.reason


def test_an_agent_stopped_at_the_time_limit_counts_at_harbors_reward(tmp_path):
    h = check_trial(make_trial(tmp_path, "owner__repo-1__tmo", reward=1, exception="AgentTimeoutError"))
    assert h.valid and h.agent_timeout and h.reward == 1


def test_a_time_limit_hit_while_pi_was_failing_on_rate_limits_is_still_invalid(tmp_path):
    events = [{"type": "auto_retry_start", "errorMessage": "429 Too Many Requests"},
              {"type": "auto_retry_end", "success": False, "finalError": "429 Too Many Requests"}]
    h = check_trial(make_trial(tmp_path, "owner__repo-1__tm2", reward=0, exception="AgentTimeoutError",
                               pi_events=events))
    assert not h.valid and h.agent_timeout and h.reason.startswith("rate limit")


def test_an_f_run_killed_at_the_time_limit_without_a_trajectory_counts(tmp_path):
    t = make_f_trial(tmp_path, "t__tmo", reward=1, trajectory=False)
    (t / "result.json").write_text(json.dumps({"exception_info": {"exception_type": "AgentTimeoutError"}}))
    h = check_trial(t)
    assert h.valid and h.agent_timeout
