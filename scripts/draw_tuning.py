#!/usr/bin/env python3
"""Draw the tuning set: a seeded random sample of task ids, so the choice is not cherry-picked.

    uv run harbor datasets download swe-rebench/swe-rebench-leaderboard --export -o <dir>
    uv run scripts/draw_tuning.py --dataset-dir <dir>/swe-rebench-leaderboard --seed 20261210 --n 20

Writes tasks/tuning.txt (the sample, in draw order) and tasks/f-subset.txt (its first 10 lines,
for configuration F). The same seed and listing always give the same list; record both in TUNING.md.
"""
from __future__ import annotations

import argparse
import random
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def task_ids(dataset_dir: Path) -> list[str]:
    """Every task folder in the exported dataset (one with a task.toml), sorted by name."""
    return sorted(p.parent.name for p in dataset_dir.glob("*/task.toml"))


def draw(ids: list[str], seed: int, n: int) -> list[str]:
    if n > len(ids):
        raise ValueError(f"asked for {n} tasks from a listing of {len(ids)}")
    return random.Random(seed).sample(ids, n)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset-dir", type=Path, required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--out", type=Path, default=REPO / "tasks")
    a = ap.parse_args()
    ids = task_ids(a.dataset_dir)
    sample = draw(ids, a.seed, a.n)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "tuning.txt").write_text("".join(t + "\n" for t in sample))
    (a.out / "f-subset.txt").write_text("".join(t + "\n" for t in sample[:10]))
    print(f"drew {len(sample)} of {len(ids)} tasks with seed {a.seed}:")
    print("\n".join(sample))


if __name__ == "__main__":
    main()
