#!/usr/bin/env python3
"""Which trials are valid results, and which must be re-run because the infrastructure failed.

A trial is invalid when:
  * Harbor recorded an exception (the environment or the agent's setup failed, a timeout hit, ...):
    Harbor does not score these, but they still need a re-run; or
  * Pi's session ended on an infrastructure error, after its automatic retries gave up
    (`auto_retry_end` with success false) or with none (`agent_end`, willRetry false):
      network   the provider could not be reached (connect timeout, reset, DNS, ...);
                runs/smoke/free-routed-D-docker3-sqlmetadata-553, 2026-12-10;
      account   no credit or a bad key; runs/smoke/pi-sonnet-5-5-circuitbreaker-67, 2026-12-07;
      rate limit  the provider kept refusing with 429 (e.g. OpenRouter's free-models-per-day limit);
                runs/smoke/free-routed-D-daytona2-sqlmetadata-553, 2026-12-10, where Pi's last event
                said only "Retry cancelled" (the error it was retrying is used then);
      no reply  the request was dropped unanswered ("The operation was aborted");
                runs/smoke/free-nemotron-circuitbreaker-67, 2026-12-07.
    Harbor scores all of these 0 with no exception, so without this check a pass rate would count
    them as unsolved tasks.

Other errors (a refused request, a context overflow, ...) and the turn cap's abort (stopReason
"aborted", not "error") leave the trial valid: they are the agent's or the provider's behaviour.

    uv run scripts/analysis/trial_health.py runs/D/tuning-1 [more job or runs folders]
    uv run scripts/analysis/trial_health.py runs/D --rerun tasks/rerun.txt   # task ids to run again
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

INFRA_ERRORS = (
    ("network", re.compile(
        r"Connect Timeout Error|UND_ERR_CONNECT_TIMEOUT|UND_ERR_SOCKET|ECONNRESET|ECONNREFUSED|ETIMEDOUT"
        r"|ENOTFOUND|EAI_AGAIN|ENETUNREACH|EHOSTUNREACH|socket hang up|fetch failed")),
    ("account", re.compile(
        r"credit balance is too low|no credits remaining|insufficient credits|^40[12]\b|invalid api key"
        r"|incorrect api key|unauthorized", re.IGNORECASE)),
    ("rate limit", re.compile(r"^429\b|rate limit exceeded|too many requests", re.IGNORECASE)),
    # The provider could not serve the request: NVIDIA's free API answers 503 "Overloaded" when a
    # request waits 15 s in its queue; 502/503/504 gateways; Anthropic's 529 overloaded_error.
    ("overloaded", re.compile(r"^5(0[234]|29)\b|overloaded|service unavailable|bad gateway|max_wait_ms", re.IGNORECASE)),
    ("no reply", re.compile(r"^The operation was aborted\.?$")),
)


@dataclass
class TrialHealth:
    trial: str
    task: str
    reward: float | None
    valid: bool
    reason: str | None
    agent_timeout: bool = False  # Harbor stopped the agent at the task's time limit (counted at its reward)


def find_trials(paths: list[Path]) -> list[Path]:
    """Trial folders under the given runs, job or trial folders (job-level result.json skipped)."""
    found = set()
    for root in paths:
        for result in [root / "result.json", *root.rglob("result.json")]:
            if result.is_file() and ((result.parent / "trial.log").is_file() or (result.parent / "agent").is_dir()):
                found.add(result.parent)
    return sorted(found)


def _pi_events(pi_txt: Path):
    if not pi_txt.is_file():
        return
    with pi_txt.open(errors="replace") as f:
        for line in f:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                yield event


def _classify(*errors: str) -> tuple[str, str] | None:
    for error in errors:
        for kind, pattern in INFRA_ERRORS:
            if error and pattern.search(error):
                return kind, error
    return None


def infra_failure(pi_txt: Path) -> tuple[str, str] | None:
    """(kind, error) for the infrastructure error that ended Pi's session, if one did."""
    retrying = ""  # the error Pi's automatic retry was last retrying
    for event in _pi_events(pi_txt):
        kind = event.get("type")
        if kind == "auto_retry_start":
            retrying = str(event.get("errorMessage") or "")
            continue
        if kind == "auto_retry_end" and event.get("success") is False:
            found = _classify(str(event.get("finalError") or ""), retrying)
        elif kind == "agent_end" and not event.get("willRetry"):
            last = (event.get("messages") or [{}])[-1]
            found = _classify(str(last.get("errorMessage") or "")) if last.get("stopReason") == "error" else None
        else:
            continue
        if found:
            return found
    return None


# Configuration F runs mini-swe-agent, not Pi. Its trajectory's info.exit_status is "Submitted" or
# "LimitsExceeded" when the agent finished, or the name of the exception that ended it (LiteLLM's
# errors after its own retries).
AGENT_TIMEOUT = "AgentTimeoutError"

MINI_SWE_EXIT_KINDS = {
    "RateLimitError": "rate limit",
    "APIConnectionError": "network", "Timeout": "network", "APITimeoutError": "network",
    "ServiceUnavailableError": "overloaded", "InternalServerError": "overloaded", "BadGatewayError": "overloaded",
    "AuthenticationError": "account", "PermissionDeniedError": "account", "BudgetExceededError": "account",
}


def is_mini_swe(trial: Path) -> bool:
    agent = trial / "agent"
    return (agent / "mini-swe-agent.txt").is_file() or (agent / "mini-swe-agent.trajectory.json").is_file() \
        or '"mini-swe-agent"' in ((trial / "config.json").read_text() if (trial / "config.json").is_file() else "")


def mini_swe_failure(trial: Path) -> tuple[str, str] | None:
    """(kind, error) when an F trial's agent ended on an infrastructure error or left no trajectory."""
    path = trial / "agent" / "mini-swe-agent.trajectory.json"
    if not path.is_file():
        return "agent", "no mini-swe-agent trajectory"
    try:
        info = json.loads(path.read_text()).get("info") or {}
    except ValueError:
        return "agent", "unreadable mini-swe-agent trajectory"
    status = str(info.get("exit_status") or "")
    if status in MINI_SWE_EXIT_KINDS:
        return MINI_SWE_EXIT_KINDS[status], f"{status}: {str(info.get('submission') or '')[:120]}"
    return None


def check_trial(trial: Path) -> TrialHealth:
    task = trial.name.rpartition("__")[0] or trial.name
    reward_txt = trial / "verifier" / "reward.txt"
    reward = float(reward_txt.read_text().strip()) if reward_txt.is_file() else None
    result = json.loads((trial / "result.json").read_text()) if (trial / "result.json").is_file() else {}
    exception = (result.get("exception_info") or {}).get("exception_type")
    # An agent stopped at the task's own time limit is scored at the reward Harbor's verifier gave it,
    # as Harbor scores it, unless the session also ended on an infrastructure error (rule since
    # 2026-12-11 19:30 UTC; before, every Harbor exception made a trial invalid; RESULTS.md reports both).
    timeout = exception == AGENT_TIMEOUT
    if exception and not timeout:
        return TrialHealth(trial.name, task, reward, False, f"harbor: {exception}")
    if is_mini_swe(trial):
        failure = mini_swe_failure(trial)
        if timeout and failure and failure[0] == "agent":
            failure = None  # killed at the time limit before it could write its trajectory
    else:
        failure = infra_failure(trial / "agent" / "pi.txt")
    if failure:
        kind, error = failure
        return TrialHealth(trial.name, task, reward, False, f"{kind}: {error[:160]}", agent_timeout=timeout)
    return TrialHealth(trial.name, task, reward, True, None, agent_timeout=timeout)


def rerun_tasks(healths: list[TrialHealth]) -> list[str]:
    """Task ids with at least one invalid trial, each once, in order."""
    return list(dict.fromkeys(h.task for h in healths if not h.valid))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", type=Path)
    ap.add_argument("--rerun", type=Path, help="write the task ids to run again to this file")
    a = ap.parse_args()
    healths = [check_trial(t) for t in find_trials(a.paths)]
    if not healths:
        print("no trials found", file=sys.stderr)
        return 1
    for h in healths:
        reward = "-" if h.reward is None else f"{h.reward:g}"
        print(f"{h.trial:50} reward {reward:>3}  {'valid' if h.valid else 'INVALID ' + (h.reason or '')}")
    rerun = rerun_tasks(healths)
    print(f"{len(healths) - sum(not h.valid for h in healths)} valid, {sum(not h.valid for h in healths)} invalid; "
          f"{len(rerun)} task(s) to re-run")
    if a.rerun:
        a.rerun.write_text("".join(t + "\n" for t in rerun))
        print(f"wrote {a.rerun}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
