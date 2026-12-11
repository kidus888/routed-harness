# Policy replay

A policy change is checked against past runs before it ships: the recorded conversations are fed
back through the router under the changed policy, and each call's tier is compared with the tier
that actually ran. The tool is `plugin/scripts/replay.ts` (module `plugin/src/replay.ts`, tested in
`plugin/test/replay.test.ts`). It rebuilds every call's signals from the recorded Pi session and
re-applies the policy with the rules engine, using the recorded usage and timestamps.

**What a replay cannot show.** It cannot say whether a task would still pass, or what the agent
would have done differently on another model: from the first changed call on, the real run and the
replayed one diverge, and the replay keeps following the recorded conversation. Its numbers are
the routing decisions the changed policy would have made on the same conversation, and an estimate
of their cost.

## The change

`step_up.failed_commands_in_last_3_turns`: **2 → 3** in `policy/policy.yaml` (policy 1.2.0). The
agent would need three failed shell commands in its last three turns, not two, before the router
steps up from the small model to the large one.

## Prediction

Written on 2026-12-11 at 13:25 UTC, before running the replay. Traces: the seven D tuning trials
finished at that time, `runs/D/tuning-D-01` to `runs/D/tuning-D-07` (D-08 was still running and is
left out).

1. **Fidelity check.** Replaying with the unchanged policy 1.2.0 changes 0 calls in all seven trials.
   (Replaying a 1.2.0 run gave 0 of 51 changes on 2026-12-11.)
2. **Fewer step-ups and switches.** The seven trials switched 9 times in total. With the threshold at
   3, about half of the failure-driven step-ups do not happen, or happen later: I expect **5 switches
   (range 3 to 7)**.
3. **Changed calls.** About **10% of calls change tier (range 3% to 20%)**, and at least 90% of the
   changed calls go from large to small. A few could go the other way, if a later step-up then
   delays its step-down.
4. **Cost.** The modelled cost at published prices falls by **5% to 15%** over the seven trials. The
   model: each call is priced at its tier's prices, and its cache-read tokens count as cached only
   when the previous call ran on the same tier; otherwise they count as uncached input.
5. **Which tasks.** The changes concentrate in the trials that switched most (D-01 with 4 switches),
   and the trials with no switch (D-04, D-05, D-06) stay unchanged unless a failure-driven step-up
   was blocked by another rule there.

## Result

Run on 2026-12-11 at about 13:30 UTC, after the prediction was committed (`cd3e862`). Command:

```sh
uv run scripts/analysis/replay_policy.py --policy replay/policy-failures-3.yaml runs/D/tuning-D-0{1..7}
```

`replay/policy-failures-3.yaml` is `policy/policy.yaml` with the one threshold changed (and its version
set to 1.2.1). The full per-trial tables are in `replay/`:

| Replay | Calls | Changed | Switches | Modelled cost, published prices (est.) | File |
|---|---|---|---|---|---|
| Unchanged 1.2.0, session as recorded | 552 | 10 (1.8%) | 9 → 9 | $0.7234 → $0.7155 | `replay/unchanged-1.2.0.errors-kept.md` |
| Unchanged 1.2.0, failed requests dropped | 423 | **0** | 9 → 9 | $0.7234 → $0.7234 | `replay/unchanged-1.2.0.errors-dropped.md` |
| **Threshold 3, failed requests dropped** | 423 | **39 (9.2%)**, all large → small | **9 → 9** | $0.7234 → $0.6398 (**−11.6%**) | `replay/failures-3.errors-dropped.md` |
| Threshold 3, session as recorded | 552 | 74 (13.4%) | 9 → 9 | $0.7234 → $0.6534 (−9.7%) | `replay/failures-3.errors-kept.md` |

### The fidelity check failed first, and why

Replaying the unchanged policy should change nothing; on the recorded files it changed 10 calls in
three trials (D-01, D-03, D-07), all from large to small, each a step down that came too early.
All three had rate-limited requests; D-02 had them too but replayed unchanged, and the three trials
without any (D-04, D-05, D-06) replayed exactly. The NVIDIA free API refused many requests with HTTP 429, and Pi
retried them. Pi's session file keeps each refused request's error reply. The live plugin never
counted those as turns: a retry keeps its turn number and stays on the same model
(`no_switch.retry_sticky`). The replay counts every assistant message in the session as a turn, so
its counts of calm turns run ahead of the live ones. In D-07, call 25 ran at live turn 18 but replay
turn 24; D-07 had 6 refused requests.

The replay code is part of the frozen plugin, so it was not changed. Instead,
`scripts/analysis/replay_policy.py` (default `--drop-errors`) gives it a copy of the session without
the error replies, and the decision records without the requests that got them; the retry that
succeeded takes over the reason and time of the first request of its chain. With that, the
unchanged policy reproduces all 423 live decisions exactly. The candidate is judged on that
replay.

### The candidate: step-ups come later, not less often

Call numbers below count only the requests that got a reply (the numbering of the replay with the
refused requests dropped).

- **D-01 and D-07:** the agent failed again on the next turn, so the third failure arrived one call
  later and the step-up came one call later (1 changed call each).
- **D-03 (flax):** the agent never had three failed commands in three turns. The live run stepped up at
  call 15 on two failures. Under the candidate it stays on the small model until call 52, where a
  different rule steps it up (the same file edited 4 times in 8 turns), then steps down at call 55,
  as the live run did. That one trial holds 37 of the 39 changed calls and most of the cost saving
  (−34% for the trial).
- The other step-up rules (same-file edits, turns without progress) act as a backstop, so the
  number of switches stays at 9.

### Prediction against result

| # | Predicted | Result | Held? |
|---|---|---|---|
| 1 | Unchanged policy changes 0 calls | 10 changed on the recorded files; 0 after dropping the refused requests | **No** as stated: I did not foresee the retries |
| 2 | Switches 9 → about 5 (3 to 7) | 9 → 9 | **No**: step-ups were delayed, not removed |
| 3 | About 10% of calls change (3% to 20%), at least 90% large → small | 9.2%, all large → small | Yes |
| 4 | Modelled cost 5% to 15% lower | 11.6% lower | Yes |
| 5 | Changes concentrate in D-01; trials with no switch unchanged | Concentrated in D-03 (37 of 39); D-01 had 1; no-switch trials unchanged | **Half**: wrong trial |

What the replay cannot say is whether D-03 would still have passed with 37 more calls on the small
model. The live run passed after stepping up at call 15. The candidate is not adopted: the policy
is frozen for the held-out runs, and a saving that rests on one trial, with an unknown effect on
its outcome, is not evidence enough to change it.
