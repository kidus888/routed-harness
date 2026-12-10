# Tuning set

20 tasks, drawn at random on 2026-12-10 before any tuning run, from a SWE-rebench window older than
the newest one (the brief: "Choose about 20 tasks from SWE-rebench windows older than the newest
one, and commit the list before you start tuning. Tune only on these.").

- **Dataset:** `swe-rebench/swe-rebench-leaderboard@latest` (Harbor registry; 860 Python tasks,
  created 2025-01-03 to 2026-05-12, all older than the held-out window of 15 May to 1 July 2026).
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

**Known difference from the held-out set:** the held-out tasks come from
`ibragim-badertdinov/swe-rebench-07-2026` (Go, Java, Python, Rust and TypeScript); every tuning
task is Python, because the older leaderboard windows in Harbor are Python only. Rules tuned on Python
signals (for example recognising pytest output) may hold less well on the other languages.
