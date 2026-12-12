import json
from pathlib import Path

from scripts.run_queue import after_run, next_task, task_status


def make_trial(job: Path, task: str, suffix: str, reward=1, exception=None):
    t = job / f"{task[:32]}__{suffix}"
    (t / "agent").mkdir(parents=True)
    (t / "result.json").write_text(json.dumps({
        "task_name": f"swe-rebench/{task}",
        "exception_info": {"exception_type": exception} if exception else None,
        "verifier_result": {"rewards": {"reward": reward}},
    }))


def test_task_status_counts_valid_and_all_trials(tmp_path):
    runs = tmp_path / "runs" / "A"
    make_trial(runs / "q-01", "owner__repo-1", "aaa", exception="AgentSetupTimeoutError")
    make_trial(runs / "q-02", "owner__repo-1", "bbb", reward=0)
    make_trial(runs / "q-03", "owner__repo-2", "ccc", exception="AgentSetupTimeoutError")
    st = task_status(runs, "q")
    assert st["owner__repo-1"] == (2, 1)   # (trials, valid trials)
    assert st["owner__repo-2"] == (1, 0)


def test_next_task_takes_the_first_ready_task_that_still_needs_a_valid_run():
    tasks = ["a__x-1", "b__y-2", "c__z-3", "d__w-4"]
    status = {"a__x-1": (1, 1), "b__y-2": (1, 0)}
    ready = {"a__x-1", "b__y-2", "d__w-4"}
    assert next_task(tasks, status, ready.__contains__, max_tries=3) == "b__y-2"


def test_next_task_skips_tasks_out_of_tries_and_waits_when_none_ready():
    tasks = ["a__x-1", "b__y-2", "c__z-3"]
    status = {"a__x-1": (1, 1), "b__y-2": (3, 0)}
    assert next_task(tasks, status, lambda t: t != "c__z-3", max_tries=3) is None   # c not ready yet: wait
    assert next_task(tasks, status, lambda t: True, max_tries=3) == "c__z-3"


def test_wait_until_online_waits_out_an_outage():
    from scripts.run_queue import wait_until_online
    answers, slept = iter([False, False, True]), []
    waited = wait_until_online(lambda: next(answers), sleep=slept.append, every_s=60)
    assert waited == 120 and slept == [60, 60]


def test_wait_until_online_returns_at_once_when_online():
    from scripts.run_queue import wait_until_online
    assert wait_until_online(lambda: True, sleep=lambda s: None) == 0


def test_after_run_waits_on_a_busy_model_api_then_gives_up():
    assert after_run(4, busy_streak=0, max_busy=30) == "wait"
    assert after_run(4, busy_streak=29, max_busy=30) == "wait"
    assert after_run(4, busy_streak=30, max_busy=30) == "stop"


def test_after_run_stops_on_refusal_or_credit_and_goes_on_otherwise():
    assert after_run(2, busy_streak=0, max_busy=30) == "stop"
    assert after_run(3, busy_streak=0, max_busy=30) == "stop"
    assert after_run(0, busy_streak=5, max_busy=30) == "next"
    assert after_run(1, busy_streak=0, max_busy=30) == "next"


def test_claim_job_skips_existing_jobs_and_names_another_queue_claimed(tmp_path):
    from scripts.run_queue import claim_job
    runs, scratch = tmp_path / "A", tmp_path / ".queue"
    runs.mkdir(); scratch.mkdir()
    for n in (1, 2, 4):  # a gap: job 03 was claimed by a queue that has not started it yet
        (runs / f"tuning-A-{n:02d}").mkdir()
    (scratch / "tuning-A-03.claim").mkdir()
    assert claim_job(runs, scratch, "tuning-A") == "tuning-A-05"
    assert claim_job(runs, scratch, "tuning-A") == "tuning-A-06"
    assert claim_job(tmp_path / "B", scratch, "tuning-B") == "tuning-B-01"


def test_next_task_with_passes_runs_the_tasks_with_fewest_valid_trials_first():
    tasks = ["a__x-1", "b__y-2", "c__z-3"]
    status = {"a__x-1": (2, 2), "b__y-2": (1, 1), "c__z-3": (3, 1)}
    assert next_task(tasks, status, lambda t: True, max_tries=3, passes=1) is None
    assert next_task(tasks, status, lambda t: True, max_tries=3, passes=3) == "b__y-2"
    assert next_task(tasks[::-1], status, lambda t: True, max_tries=3, passes=3) == "c__z-3"


def test_passes_cap_counts_invalid_trials_only():
    from scripts.run_queue import pending
    tasks = ["a__x-1", "b__y-2"]
    status = {"a__x-1": (4, 1), "b__y-2": (3, 0)}   # a: 3 invalid, b: 3 invalid
    assert pending(tasks, status, max_tries=3, passes=2) == []
    assert pending(tasks, status, max_tries=4, passes=2) == ["a__x-1", "b__y-2"]
    assert pending(tasks, status, max_tries=3) == []   # passes=1 keeps the old rule


def test_past_compares_utc_clock_time():
    import calendar
    from scripts.run_queue import past
    t = calendar.timegm((2026, 12, 12, 15, 29, 0, 0, 0, 0))
    assert not past(None, t) and not past("15:30", t)
    assert past("15:30", t + 60) and past("09:00", t)
