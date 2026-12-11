# Tuning set

20 tasks, drawn at random on 2026-12-10 before any tuning run, from a SWE-rebench window older than
the newest one (the brief: "Choose about 20 tasks from SWE-rebench windows older than the newest
one, and commit the list before you start tuning. Tune only on these.").

- **Dataset:** `swe-rebench/swe-rebench-leaderboard@latest` (Harbor registry; 860 Python tasks,
  created 2025-01-03 to 2026-05-12).
  The registry lists two versions with 860 tasks each, `sha256:c90d7716…` and `sha256:ebe7444e…`
  (the smoke runs used the second); `@latest` did not print which it resolved to.
- **Listing:** the 860 task names, sorted, one per line: SHA-256 `2cf52189e6b6a567f4dd4f54e837522702015817972e94b708a66753b84686ae`.
- **Draw:** `random.Random(20261210).sample(sorted_names, 20)`. The seed is the date of the draw,
  chosen before seeing the result.

```sh
uv run harbor datasets download swe-rebench/swe-rebench-leaderboard --export -o <dir>
python3 scripts/draw_tuning.py --dataset-dir <dir>/swe-rebench-leaderboard --seed 20261210 --n 20
```

- `tasks/tuning.txt`: the 20 tasks, in draw order.
- `tasks/f-subset.txt`: its first 10 lines, for configuration F (A's model in a second Harbor agent).

**How the held-out set relates to this one:** the brief expected the held-out tasks to come from a
newer window (15 May to 1 July 2026), possibly in other languages. The list that arrived on 2026-12-11
(`HELDOUT.md`) is instead five Python tasks from this same dataset, created 2026-04-12 to 2026-05-07,
so they are not newer than the tuning tasks. None of the five is in `tasks/tuning.txt`. Rules tuned on
these Python tasks (for example recognising pytest output) therefore apply to the held-out tasks
directly, and a held-out result cannot show how the policy behaves on newer tasks or other languages.
