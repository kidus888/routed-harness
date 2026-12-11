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

Not run yet.
