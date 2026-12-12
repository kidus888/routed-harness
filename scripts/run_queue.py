#!/usr/bin/env python3
"""Run one configuration over a task list on local Docker, one task at a time, as images arrive.

    uv run scripts/run_queue.py --config A --tasks tasks/tuning.txt --label tuning-A

Each pass picks the first task in the list that has fewer than --passes valid trials (default 1),
has had fewer than --max-tries invalid trials, and whose task image is ready; with --passes above 1
the tasks with the fewest valid trials go first, so a second pass covers every task before a third
starts. With --until HH:MM no new trial starts after that UTC time (a trial already running ends
normally). An image is ready when scripts/prefetch_images.sh built it or an earlier Harbor run kept
it. The queue runs the task with scripts/run_config.py as job <label>-<NN> under
runs/<config>/. A trial that ended on an infrastructure failure (scripts/analysis/trial_health.py)
is retried in a later pass. When no task is ready it waits --wait-s seconds and looks again; it ends
when every task has its valid trials or is out of tries. Before each run it waits, without using a
try, until the model API answers (this machine's Wi-Fi drops). If run_config.py finds the model API
busy (exit 4: its preflight call got 429, 5xx or a timeout) it waits --busy-wait-s seconds and tries
the same task again, giving up after --max-busy refusals in a row. It stops at once if run_config.py
refuses for any other reason (exit 2) or Daytona asks for credit (exit 3).

Two queues may share a configuration and label (to run it in two slots): each job name is claimed
atomically (an empty folder runs/.queue/<job>.claim), so they never pick the same <NN>, and
--reverse makes one of them walk the task list from the end, so they meet in the middle. They can
still both run the task they meet on; that only adds a repeat.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from scripts.analysis.trial_health import check_trial, find_trials  # noqa: E402
from scripts.run_config import read_tasks  # noqa: E402


def trial_task(trial: Path) -> str:
    """Full task id of a trial (folder names cut task ids at 32 characters)."""
    try:
        name = json.loads((trial / "result.json").read_text()).get("task_name") or ""
    except (ValueError, OSError):
        name = ""
    return name.rpartition("/")[2] or trial.name.rpartition("__")[0]


def task_status(config_dir: Path, label: str) -> dict[str, tuple[int, int]]:
    """task id -> (trials, valid trials) over the jobs <label>-* in config_dir."""
    out: dict[str, tuple[int, int]] = {}
    jobs = sorted(config_dir.glob(f"{label}-*")) if config_dir.is_dir() else []
    for trial in find_trials(jobs):
        task = trial_task(trial)
        n, valid = out.get(task, (0, 0))
        out[task] = (n + 1, valid + int(check_trial(trial).valid))
    return out


def needs_run(status: dict[str, tuple[int, int]], task: str, max_tries: int, passes: int = 1) -> bool:
    """True while the task has fewer than `passes` valid trials and fewer than max_tries invalid ones."""
    n, valid = status.get(task, (0, 0))
    return valid < passes and n - valid < max_tries


def next_task(tasks: list[str], status: dict[str, tuple[int, int]], ready: Callable[[str], bool],
              max_tries: int, passes: int = 1) -> str | None:
    """The ready task with the fewest valid trials that still needs a run (list order breaks ties)."""
    todo = [t for t in tasks if needs_run(status, t, max_tries, passes) and ready(t)]
    return min(todo, key=lambda t: status.get(t, (0, 0))[1]) if todo else None


def pending(tasks: list[str], status: dict[str, tuple[int, int]], max_tries: int, passes: int = 1) -> list[str]:
    return [t for t in tasks if needs_run(status, t, max_tries, passes)]


def past(until: str | None, now: float | None = None) -> bool:
    """True once the UTC clock time `until` ("HH:MM", today) has passed."""
    if not until:
        return False
    t = time.gmtime(time.time() if now is None else now)
    hh, mm = (int(x) for x in until.split(":"))
    return (t.tm_hour, t.tm_min) >= (hh, mm)


MODEL_API = "https://integrate.api.nvidia.com/v1/models"


def online(url: str = MODEL_API) -> bool:
    """True when the model API answers at all (any HTTP status)."""
    try:
        urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "routed-harness"}), timeout=15)
        return True
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


def wait_until_online(check: Callable[[], bool] = online, sleep: Callable[[float], None] = time.sleep,
                      every_s: int = 60) -> int:
    """Wait until check() is True; returns the seconds waited."""
    waited = 0
    while not check():
        if waited == 0:
            print(f"[queue] {time.strftime('%H:%M:%S')} offline: the model API does not answer; waiting", flush=True)
        sleep(every_s)
        waited += every_s
    if waited:
        print(f"[queue] {time.strftime('%H:%M:%S')} back online after {waited} s", flush=True)
    return waited


def image_ready(task: str) -> bool:
    """True when the task's image (prefetched, or kept by Harbor) is in Docker."""
    t = task.lower()
    if subprocess.run(["docker", "image", "inspect", f"prefetch/{t}:latest"], capture_output=True).returncode == 0:
        return True
    out = subprocess.run(["docker", "images", "--format", "{{.Repository}}"], capture_output=True, text=True).stdout
    return any(r.startswith(t[:32] + "__") and r.endswith("__env-main") for r in out.split())


def claim_job(config_dir: Path, scratch: Path, label: str) -> str:
    """The next free job name <label>-<NN>, claimed so that a second queue cannot take it too."""
    n = len(list(config_dir.glob(f"{label}-*"))) if config_dir.is_dir() else 0
    while True:
        n += 1
        job = f"{label}-{n:02d}"
        if (config_dir / job).exists():
            continue
        try:
            (scratch / f"{job}.claim").mkdir()
        except FileExistsError:
            continue
        return job


def after_run(code: int, busy_streak: int, max_busy: int) -> str:
    """What the queue does after run_config.py exits: "next" task, "wait" and retry, or "stop"."""
    if code == 4:
        return "wait" if busy_streak < max_busy else "stop"
    return "stop" if code in (2, 3) else "next"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--tasks", required=True, type=Path)
    ap.add_argument("--label", required=True)
    ap.add_argument("--max-tries", type=int, default=3)
    ap.add_argument("--wait-s", type=int, default=300)
    ap.add_argument("--busy-wait-s", type=int, default=120)
    ap.add_argument("--max-busy", type=int, default=30)
    ap.add_argument("--reverse", action="store_true", help="walk the task list from the end")
    ap.add_argument("--passes", type=int, default=1, help="valid trials wanted per task (fewest first)")
    ap.add_argument("--until", help="UTC time HH:MM (today) after which no new trial starts")
    ap.add_argument("--ak", action="append", default=[])
    ap.add_argument("--extra-instruction-path", action="append", type=Path, default=[])
    a = ap.parse_args()
    tasks, config_dir = read_tasks(a.tasks), REPO / "runs" / a.config
    if a.reverse:
        tasks = tasks[::-1]
    scratch = REPO / "runs" / ".queue"
    scratch.mkdir(parents=True, exist_ok=True)
    busy_streak = 0
    while True:
        status = task_status(config_dir, a.label)
        left = pending(tasks, status, a.max_tries, a.passes)
        if not left:
            done = sum(1 for t in tasks if status.get(t, (0, 0))[1])
            print(f"[queue] finished: {done}/{len(tasks)} tasks have a valid trial", flush=True)
            return 0
        if past(a.until):
            print(f"[queue] {a.until} UTC reached: no new trial; {len(left)} task(s) still want a run", flush=True)
            return 0
        task = next_task(tasks, status, image_ready, a.max_tries, a.passes)
        if task is None:
            print(f"[queue] {len(left)} task(s) waiting for images; next look in {a.wait_s} s", flush=True)
            time.sleep(a.wait_s)
            continue
        wait_until_online()
        if past(a.until):
            continue
        job = claim_job(config_dir, scratch, a.label)
        one = scratch / f"{job}.txt"
        one.write_text(task + "\n")
        print(f"[queue] {time.strftime('%H:%M:%S')} {job}: {task} (try {status.get(task, (0, 0))[0] + 1})", flush=True)
        argv = [sys.executable, str(REPO / "scripts/run_config.py"), "--config", a.config, "--tasks", str(one),
                "--label", job, "--env", "docker"] + [x for k in a.ak for x in ("--ak", k)] \
            + [x for f in a.extra_instruction_path for x in ("--extra-instruction-path", str(f))]
        code = subprocess.call(argv, cwd=REPO)
        step = after_run(code, busy_streak, a.max_busy)
        if step == "wait":
            busy_streak += 1
            print(f"[queue] model API busy (exit 4, {busy_streak} in a row); trying {task} again in {a.busy_wait_s} s", flush=True)
            time.sleep(a.busy_wait_s)
            continue
        if step == "stop":
            print(f"[queue] stopped: run_config.py exited {code}", flush=True)
            return code
        busy_streak = 0


if __name__ == "__main__":
    sys.exit(main())
