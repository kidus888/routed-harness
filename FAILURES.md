# Failures

Every failure of the plugin found this week, then every incident from `PREDICTIONS.md` that happened,
matched to its prediction. Infrastructure failures that invalidated trials come last; they are not
plugin failures, but they decided which trials count.

## Plugin failures

| # | Found | What went wrong | Evidence | Effect | Status |
|---|---|---|---|---|---|
| P1 | 12-07, fake-provider runs | The cost model mis-estimated in two cases: a model switched back to was priced as if its whole cache were still warm, and the "pinned to A's model" estimate was biased upward. | `experiments/NOTES.md` (Fake-provider runs); fix and tests in `dad802f` | Switch estimates too low on a return switch; the receipt overstated what pinning would cost | Fixed 12-07 (`dad802f`), before any graded run |
| P2 | 12-08, free-model run | **Reading the code counted as "no progress".** `turns_without_progress: 6` fired at call 6 while the agent was still locating code (its first edit was at call 20), so most tasks would move to the large tier early. | `runs/smoke/free-routed-D-sqlmetadata-553/`; `experiments/NOTES.md` (policy finding 1) | Large tier used where it was not needed | Fixed in policy 1.2.0 (`d0e6246`): a successful command not made before counts as progress |
| P3 | 12-08, same run | **Step-down depends on visible tests.** The agent checked its fix with `python3 -c` scripts and never ran the test suite, so `step_down.require_tests_passing` could not fire and the task stayed on the large tier to the end. The routed run cost more than the pinned estimate ($0.188 vs $0.136 at borrowed prices). | same run; `experiments/NOTES.md` (policy finding 2) | Routing can cost more than pinning | Not fixed; `KNOWN_GAPS.md` item 17 |
| P4 | 12-10, NVIDIA smoke run | **The same-file counter never reset.** It counted edits to one file over the whole session, so once it reached its limit it held the task on the large tier for good: 104 of 114 calls. | `runs/smoke/nvidia2-routed-D-sqlmetadata-553/`; commit `d0e6246` | Large tier for almost the whole task | Fixed in policy 1.2.0: only the last 8 turns count. Replaying the same run under 1.2.0 puts 16 of 114 calls on the large tier |
| P5 | 12-11, container check | **Engine 2's first call took over 3 s**, the engine time limit, so the policy fell back to the current tier without its advice. | `experiments/container/delegate-check-0940/`; commit `d0e6246` | First-call advice lost | Fixed in policy 1.2.0: limit raised to 6 s. In E's runs, no engine-2 call has timed out; 2 of its first 5 fresh answers took 4.8 s, which the old limit would have cut (`engine.output.latencyMs` in the decision records) |
| P6 | 12-11, tuning D-01 to D-07 | **The sub-task level is never used.** The agent called `delegate` 0 times in 7 tuning tasks on plugin 0.2.0; a nudge in the tool's description (plugin 0.2.1, `3c2cdbc`) did not change that. | `results/trials.csv`, column `subtasks` (all 0); `runs/smoke/D-v0.2.0-before-nudge/` | The second routing level was built and tested but did nothing in graded runs | Not fixed; `KNOWN_GAPS.md` item 14 |
| P7 | 12-11, tuning D-05 | **The small model wrote a tool call as text.** At call 38, Laguna ended its message with `<tool_call>read<arg_key>path</arg_key>…` as plain text (stop reason `stop`). Pi took that as the final answer and ended the run; reward 0. The plugin had routed that call to the small tier. | `runs/D/tuning-D-05/omni-us__jsonargparse-667__REQxQsF/agent/pi/sessions/` (last assistant message) | A failed task that a working tool call might have continued. Pinned A also failed this task, so the pair does not differ. | Not fixed; the plugin does not look at replies. `KNOWN_GAPS.md` item 16 |
| P8 | 12-11, reading the floor code against task texts | **The text floor matches substrings.** `auth/` also matches `oauth/`, and `security/` matches links such as `…/security/advisories`. | `policy/policy.yaml` (`floors`); `POLICY.md` | Can raise the tier when not needed (safe direction). Did not fire in any tuning or held-out run: no floor fired there at all (`traces/`, `floorsApplied`) | Not fixed (frozen); `KNOWN_GAPS.md` item 15 |
| P9 | 12-11, the replay | **The frozen replay tool counts refused requests as turns.** Pi's session keeps the error reply to each 429; the replay counted each as a turn, so the unchanged policy "changed" 10 of 552 calls. | `REPLAY.md`; `replay/unchanged-1.2.0.errors-kept.md` vs `replay/unchanged-1.2.0.errors-dropped.md` | A replay of a run with 429s was wrong | Fixed outside the frozen plugin: `scripts/analysis/replay_policy.py` drops error replies first (0 of 423 calls changed) |
| P10 | 12-11, comparing estimates with usage | **Stay and switch estimates drift on some calls.** Against the provider's reported tokens priced the same way, the estimate for the model that ran was within 3% at the median, but 31% off at the 90th percentile and up to 127% on one call. Of 563 calls, 55 cost over 30% more than estimated: on the same model as the call before, NVIDIA read less from cache than the estimate assumed, and in 21 of them nothing at all. 2 cost over 30% less. | `scripts/analysis/stats.py --set estimates` (table in `RESULTS.md`) | A switch decision near the payback threshold could go the wrong way | Not fixed; the 10 switches were within −18% to +23% |
| P11 | 12-11, collecting results | **With routing off, the plugin records no latency.** In A and B, `latencyMs` is null in every usage record. | `runs/A/*/agent/router/usage.jsonl` | Per-call latency for A and B had to come from elsewhere | Worked around: `results/calls.csv` takes each call's time from Pi's session (`durationMs`) for every configuration |

## Predicted incidents (`PREDICTIONS.md`)

Checked by `scripts/analysis/detect_incidents.py`, which codes each "occurred if" line as written, over
the tuning and held-out trials of A, B, D, E and best (injection, smoke and F runs do not count).
The predictions were written for the OpenRouter pool and policy 1.1.0. The pool moved to NVIDIA's
free API on 12-10, after the interim (commit `92441de`; the OpenRouter account had no credit), so two incidents could not be
tested as written; they score as not having happened.

| ID | Incident | Predicted | Happened | Notes |
|---|---|---|---|---|
| S1 | Concurrent sessions overrun the shared key's rate limit | 0.45 | **Yes** | The predicted mechanism |
| S2 | A sub-task prompt prefix keeps the cache cold | 0.15 | No | No trial had a sub-task (P6), so it could not happen |
| S3 | A provider failure is scored as a failed task | 0.70 | **Yes** | Caught by the trial check and re-run |
| S4 | Two cost readings disagree because usage fields differ | 0.50 | No (untestable) | Harbor's `cost_usd` is empty for every trial: NVIDIA reports no cost, so there is no second reading |

Every trial where each fired, and the score (`scripts/analysis/detect_incidents.py`):

<!-- BEGIN:incidents -->
<!-- END:incidents -->

**S1 as it happened.** The mechanism was the predicted one: no limit shared across sessions, and up
to four Pi sessions on one key. NVIDIA's free API refused a large share of all requests with HTTP 429
(column "Rate-limited requests" in `RESULTS.md`). Pi's retries (8, waiting up to 60 s) recovered most of them; the rest
ended the session (S3).

**S3 as it happened.** Every infrastructure failure was caught by the trial check and re-run, as
`README.md` describes; none is counted as an unsolved task in `RESULTS.md`. Causes: 429 retries
exhausted, and a connection timeout when this machine's network (a phone hotspot) dropped at about
13:42 UTC on 12-11, which ended two held-out trials at once.

## Infrastructure failures that invalidated trials

**Interrupted, not scored.** The session that ran the queues on this laptop ended at about 13:55 UTC
on 12-11 and took its runs with it. Three trials stopped midway with no result, so they are neither
counted nor in the table below: `runs/A/heldout-A-04/` (copier), `runs/D/heldout-D-02/`
(hermes-webui) and `runs/F/smoke-F-01/` (adbutils). The queues were restarted at 17:18 UTC, detached
from the session, and ran those tasks again under new job numbers.


<!-- BEGIN:infra -->
<!-- END:infra -->
