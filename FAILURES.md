# Failures

Every failure of the plugin found this week, then every incident from `PREDICTIONS.md` that happened,
matched to its prediction. Infrastructure failures that invalidated trials come last; they are not
plugin failures, but they decided which trials count.

## Plugin failures

| # | Found | What went wrong | Evidence | Effect | Status |
|---|---|---|---|---|---|
| P1 | 12-07, fake-provider runs | The cost model mis-estimated in two cases: a model switched back to was priced as if its whole cache were still warm, and the "pinned to A's model" estimate was biased upward. | `experiments/NOTES.md` (Fake-provider runs); fix and tests in `dad802f` | Switch estimates too low on a return switch; the receipt overstated what pinning would cost | Fixed 12-07 (`dad802f`), before any graded run |
| P2 | 12-08, free-model run | **Reading the code counted as "no progress".** `turns_without_progress: 6` fired at call 6 while the agent was still locating code (its first edit was at call 20), so most tasks would move to the large tier early. | `runs/smoke/free-routed-D-sqlmetadata-553/`; `experiments/NOTES.md` (policy finding 1) | Large tier used where it was not needed | Fixed in policy 1.2.0 (`d0e6246`): a successful command not made before counts as progress |
| P3 | 12-08, same run | **Step-down depends on visible tests.** The agent checked its fix with `python3 -c` scripts and never ran the test suite, so `step_down.require_tests_passing` could not fire and the task stayed on the large tier to the end. The routed run cost more than the pinned estimate ($0.188 vs $0.136 at borrowed prices). | same run; `experiments/NOTES.md` (policy finding 2) | Routing can cost more than pinning | Not fixed; `KNOWN_GAPS.md` |
| P4 | 12-10, NVIDIA smoke run | **The same-file counter never reset.** It counted edits to one file over the whole session, so once it reached its limit it held the task on the large tier for good: 104 of 114 calls. | `runs/smoke/nvidia2-routed-D-sqlmetadata-553/`; commit `d0e6246` | Large tier for almost the whole task | Fixed in policy 1.2.0: only the last 8 turns count. Replaying the same run under 1.2.0 puts 16 of 114 calls on the large tier |
| P5 | 12-11, container check | **Engine 2's first call took over 3 s**, the engine time limit, so the policy fell back to the current tier without its advice. | `experiments/container/delegate-check-0940/`; commit `d0e6246` | First-call advice lost | Fixed in policy 1.2.0: limit raised to 6 s. In E's runs, no engine-2 call has timed out; 2 of its first 5 fresh answers took 4.8 s, which the old limit would have cut (`engine.output.latencyMs` in the decision records) |
| P6 | 12-11, tuning D-01 to D-07 | **The sub-task level is never used.** The agent called `delegate` 0 times in 7 tuning tasks on plugin 0.2.0; a nudge in the tool's description (plugin 0.2.1, `3c2cdbc`) did not change that. | `results/trials.csv`, column `subtasks` (all 0); `runs/smoke/D-v0.2.0-before-nudge/` | The second routing level was built and tested but did nothing in graded runs | Not fixed; `KNOWN_GAPS.md` |
| P7 | 12-11, tuning D-05; held-out D and B; tuning E | **The small model writes tool calls as text, and Pi ends the run.** Laguna ended its message with `<tool_call>read<arg_key>path</arg_key>…</tool_call>` as plain text (stop reason `stop`); Pi takes that as the agent's final answer, so the task ends unfinished. It ended **8 trials, every one on the small model**: D 4 of 32 (tuning D-05, jsonargparse, call 38; held-out D-04 hermes-webui, call 37; D-05 pyinfra, call 17; D-08 fusesoc, call 27), B 2 of 5 (held-out B-01 hermes-webui, B-04 fusesoc) and E 2 of 18 (tuning E-10 dspy, E-12 fabric-cicd). It never happened on the large model (A: 0 of 20 trials). | the last assistant message in each trial's `agent/pi/sessions/*.jsonl`, e.g. `runs/D/heldout-D-08/olofk__fusesoc-776_interface__VSFHxcs/` | **The main cause of the held-out pass-rate gap.** A solved fusesoc; both D and B lost it this way. On hermes-webui and pyinfra A failed too. The plugin routed those calls to the small tier and does not read replies | Not fixed (frozen). A fix would be outside routing: detect a reply that is a tool call in text and re-ask, or step up when it happens. `KNOWN_GAPS.md` |
| P8 | 12-11, reading the floor code against task texts | **The text floor matches substrings.** `auth/` also matches `oauth/`, and `security/` matches links such as `…/security/advisories`. | `policy/policy.yaml` (`floors`); `POLICY.md` | Can raise the tier when not needed (safe direction). Did not fire in any tuning or held-out run: no floor fired there at all (`traces/`, `floorsApplied`) | Not fixed (frozen); `KNOWN_GAPS.md` |
| P9 | 12-11, the replay | **The frozen replay tool counts refused requests as turns.** Pi's session keeps the error reply to each 429; the replay counted each as a turn, so the unchanged policy "changed" 10 of 552 calls. | `REPLAY.md`; `replay/unchanged-1.2.0.errors-kept.md` vs `replay/unchanged-1.2.0.errors-dropped.md` | A replay of a run with 429s was wrong | Fixed outside the frozen plugin: `scripts/analysis/replay_policy.py` drops error replies first (0 of 423 calls changed) |
| P10 | 12-11, comparing estimates with usage | **Stay and switch estimates drift on some calls.** Against the provider's reported tokens priced the same way, the estimate for the model that ran was within 3% at the median, but 31% off at the 90th percentile and up to 127% on one call. Of 563 calls, 55 cost over 30% more than estimated: on the same model as the call before, NVIDIA read less from cache than the estimate assumed, and in 21 of them nothing at all. 2 cost over 30% less. (As seen on 12-11; over all 2,951 routed calls by 12-12 the figures are 2%, 24% and 366%, `RESULTS.md`, Switches.) | `scripts/analysis/stats.py --set estimates` (table in `RESULTS.md`) | A switch decision near the payback threshold could go the wrong way | Not fixed; the 10 switches were within −18% to +23% |
| P11 | 12-11, collecting results | **With routing off, the plugin records no latency.** In A and B, `latencyMs` is null in every usage record. | `runs/A/*/agent/router/usage.jsonl` | Per-call latency for A and B had to come from elsewhere | Worked around: `results/calls.csv` takes each call's time from Pi's session (`durationMs`) for every configuration |
| P12 | 12-12, held-out D-09 (ytmusicapi) | **A step up is undone on the next call, and the switch budget then locks the small tier.** `step_up.no_progress` moved the task to the large tier at call 45, and `step_down.calm` moved it back at call 46: the calm-turn count and "tests now passing" do not reset at a step up, so the step-down condition still held. The same pair fired at calls 57 and 59. That used all 4 switches (`max_switches_per_task`); from call 65, `no_switch.max_switches` blocked 106 more step-ups while the agent went 111 turns without progress on the small tier, and the task failed. | `traces/D/heldout/sigma67__ytmusicapi-909_interfac__JStwKZV.jsonl` (decisions 45, 46, 57, 59, 65); `plugin/src/policy.ts` (steps 3, 4, 6) | One held-out task spent 174 of 177 calls on the small tier although the policy wanted the large one from call 65 on | Not fixed (frozen). A fix: reset the calm count at a step up, and let a step up that the switch cap blocks still happen when the last switch was down |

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
Trials checked: 130 (tuning and held-out; A, B, D, E, best). With sub-tasks: 0. With a cost reported by Harbor: 0.

| Incident | Predicted | Occurred | Trials where it fired |
|---|---|---|---|
| S1 | 0.45 | yes | 85: `runs/A/heldout-A-01/nesquena__hermes-webui-330_inter__bANb6pS`, `runs/A/heldout-A-02/pyinfra-dev__pyinfra-1679_interf__bdoezDW`, `runs/A/heldout-A-03/copier-org__copier-2646__pk2szm7`, `runs/A/heldout-A-06/copier-org__copier-2646__rk2k9HU`, `runs/A/heldout-A-07/copier-org__copier-2646__aHLUBMw`, `runs/A/heldout-A-08/olofk__fusesoc-776_interface__cbTZp9r`, `runs/A/heldout-A-09/sigma67__ytmusicapi-909_interfac__dWQAAXk`, `runs/A/heldout-A-10/sigma67__ytmusicapi-909_interfac__SGbUJ37`, `runs/A/heldout-A-11/sigma67__ytmusicapi-909_interfac__8b6u7Xb`, `runs/A/tuning-A-07/google__flax-5171__XLTnKeW`, `runs/A/tuning-A-08/google__flax-5171__dD4JwX7`, `runs/A/tuning-A-09/openatx__adbutils-188__7mVA3Kd`, `runs/A/tuning-A-10/omni-us__jsonargparse-667__TznbvAF`, `runs/A/tuning-A-15/ej2__python-quickbooks-381__oatnBed`, `runs/A/tuning-A-16/stanfordnlp__dspy-9478_interface__d2f3eU2`, `runs/A/tuning-A-17/stanfordnlp__dspy-9478_interface__Zutxvsm`, `runs/A/tuning-A-18/stanfordnlp__dspy-9478_interface__GMRvAPp`, `runs/A/tuning-A-19/astropy__astropy-19438__cWUFfP4`, `runs/A/tuning-A-20/microsoft__fabric-cicd-465__woAAtD8`, `runs/A/tuning-A-21/hdmf-dev__hdmf-1374__fKRh4Nk`, `runs/A/tuning-A-22/getmoto__moto-9440__DEM63ey`, `runs/A/tuning-A-24/agronholm__anyio-1134__Es9kPAS`, `runs/A/tuning-A-27/valohai__valohai-cli-321__BuizbNV`, `runs/A/tuning-A-29/keras-team__keras-22330__Sfo53nx`, `runs/A/tuning-A-30/sympy__sympy-28075__LATnFv9`, `runs/A/tuning-A-32/simonw__files-to-prompt-44__yWbMbjb`, `runs/A/tuning-A-34/schemathesis__schemathesis-4087__Pmpkqwh`, `runs/A/tuning-A-35/psd-tools__psd-tools-593__S89U2SC`, `runs/A/tuning-A-36/astronomy-commons__lsdb-1349__ymw7x2m`, `runs/A/tuning-A-37/sympy__sympy-27904__gg6oUnY`, `runs/A/tuning-A-38/astronomy-commons__lsdb-1349__BTZZvyp`, `runs/A/tuning-A-39/zarr-developers__zarr-python-301__JPuVbNn`, `runs/A/tuning-A-41/pydata__sparse-870__itUzaNo`, `runs/B/tuning-B-06/sympy__sympy-27904__oKRkw32`, `runs/B/tuning-B-08/psd-tools__psd-tools-593__gTD3MAu`, `runs/B/tuning-B-10/keras-team__keras-22330__eQJWBkP`, `runs/B/tuning-B-11/zarr-developers__zarr-python-301__2N9Q4HQ`, `runs/B/tuning-B-13/valohai__valohai-cli-321__EL3YAdv`, `runs/B/tuning-B-16/pydata__sparse-870__DA6KAo9`, `runs/B/tuning-B-18/valohai__valohai-cli-321__Cx6hs8G`, `runs/B/tuning-B-19/google__flax-5171__QhQyZqq`, `runs/B/tuning-B-21/agronholm__anyio-1134__aGB3Nmm`, `runs/B/tuning-B-27/getmoto__moto-9440__Ej8HHPf`, `runs/B/tuning-B-28/openatx__adbutils-188__Y83wmuR`, `runs/B/tuning-B-30/hdmf-dev__hdmf-1374__CAVu2nE`, `runs/B/tuning-B-34/omni-us__jsonargparse-667__7x2nRH9`, `runs/D/heldout-D-07/copier-org__copier-2646__U2nYgC3`, `runs/D/tuning-D-01/zarr-developers__zarr-python-301__NLUVaCE`, `runs/D/tuning-D-02/pydata__sparse-870__4xi4s4o`, `runs/D/tuning-D-03/google__flax-5171__KdXhEzE`, `runs/D/tuning-D-07/stanfordnlp__dspy-9478_interface__WbZoEQQ`, `runs/D/tuning-D-08/astropy__astropy-19438__nTdiK4S`, `runs/D/tuning-D-09/astropy__astropy-19438__9crkC4A`, `runs/D/tuning-D-10/astropy__astropy-19438__mYBUL6r`, `runs/D/tuning-D-12/hdmf-dev__hdmf-1374__bu8tfZJ`, `runs/D/tuning-D-13/hdmf-dev__hdmf-1374__VzXojyW`, `runs/D/tuning-D-14/hdmf-dev__hdmf-1374__ocJX2gB`, `runs/D/tuning-D-15/getmoto__moto-9440__5yiFnug`, `runs/D/tuning-D-16/agronholm__anyio-1134__39eHFKJ`, `runs/D/tuning-D-17/valohai__valohai-cli-321__EZKnznb`, `runs/D/tuning-D-18/valohai__valohai-cli-321__fNz6L4F`, `runs/D/tuning-D-19/keras-team__keras-22330__hx6nJ7r`, `runs/D/tuning-D-20/keras-team__keras-22330__LFRWSgb`, `runs/D/tuning-D-21/keras-team__keras-22330__zJHUGed`, `runs/D/tuning-D-23/sympy__sympy-27904__TGGqEMd`, `runs/D/tuning-D-25/schemathesis__schemathesis-4087__UPBnNiQ`, `runs/D/tuning-D-26/simonw__files-to-prompt-44__cjvp8nf`, `runs/D/tuning-D-27/sympy__sympy-28075__UGFiBuA`, `runs/D/tuning-D-28/astropy__astropy-19438__ZjgLojZ`, `runs/D/tuning-D-30/hdmf-dev__hdmf-1374__pgvGZnQ`, `runs/E/tuning-E-02/pydata__sparse-870__qNqqE9B`, `runs/E/tuning-E-03/pydata__sparse-870__HKnrS2A`, `runs/E/tuning-E-04/google__flax-5171__XXDiGxK`, `runs/E/tuning-E-05/google__flax-5171__HccePqD`, `runs/E/tuning-E-06/google__flax-5171__ZHNq664`, `runs/E/tuning-E-07/openatx__adbutils-188__SvHiNF5`, `runs/E/tuning-E-08/omni-us__jsonargparse-667__sWyUSyx`, `runs/E/tuning-E-11/astropy__astropy-19438__ziQshmu`, `runs/E/tuning-E-13/hdmf-dev__hdmf-1374__3TDtpZa`, `runs/E/tuning-E-15/getmoto__moto-9440__Uqpjeck`, `runs/E/tuning-E-19/psd-tools__psd-tools-593__3xWNs8q`, `runs/E/tuning-E-21/astronomy-commons__lsdb-1349__bGDwmSA`, `runs/E/tuning-E-22/schemathesis__schemathesis-4087__VuPbrQR`, `runs/E/tuning-E-23/simonw__files-to-prompt-44__aWexBTQ`, `runs/E/tuning-E-24/sympy__sympy-28075__VkVVGNj` |
| S2 | 0.15 | no | 0 |
| S3 | 0.70 | yes | 38: `runs/A/heldout-A-03/copier-org__copier-2646__pk2szm7`, `runs/A/heldout-A-05/copier-org__copier-2646__cJCn4w4`, `runs/A/heldout-A-07/copier-org__copier-2646__aHLUBMw`, `runs/A/heldout-A-09/sigma67__ytmusicapi-909_interfac__dWQAAXk`, `runs/A/heldout-A-10/sigma67__ytmusicapi-909_interfac__SGbUJ37`, `runs/A/heldout-A-11/sigma67__ytmusicapi-909_interfac__8b6u7Xb`, `runs/A/tuning-A-01/zarr-developers__zarr-python-301__Q8C65zk`, `runs/A/tuning-A-16/stanfordnlp__dspy-9478_interface__d2f3eU2`, `runs/A/tuning-A-17/stanfordnlp__dspy-9478_interface__Zutxvsm`, `runs/A/tuning-A-19/astropy__astropy-19438__cWUFfP4`, `runs/A/tuning-A-36/astronomy-commons__lsdb-1349__ymw7x2m`, `runs/A/tuning-A-38/astronomy-commons__lsdb-1349__BTZZvyp`, `runs/A/tuning-A-39/zarr-developers__zarr-python-301__JPuVbNn`, `runs/B/tuning-B-11/zarr-developers__zarr-python-301__2N9Q4HQ`, `runs/B/tuning-B-13/valohai__valohai-cli-321__EL3YAdv`, `runs/B/tuning-B-18/valohai__valohai-cli-321__Cx6hs8G`, `runs/B/tuning-B-21/agronholm__anyio-1134__aGB3Nmm`, `runs/B/tuning-B-30/hdmf-dev__hdmf-1374__CAVu2nE`, `runs/B/tuning-B-34/omni-us__jsonargparse-667__7x2nRH9`, `runs/D/heldout-D-01/nesquena__hermes-webui-330_inter__6PMFtdT`, `runs/D/heldout-D-03/nesquena__hermes-webui-330_inter__3Daaw93`, `runs/D/heldout-D-07/copier-org__copier-2646__U2nYgC3`, `runs/D/heldout-D-09/sigma67__ytmusicapi-909_interfac__JStwKZV`, `runs/D/tuning-D-08/astropy__astropy-19438__nTdiK4S`, `runs/D/tuning-D-09/astropy__astropy-19438__9crkC4A`, `runs/D/tuning-D-10/astropy__astropy-19438__mYBUL6r`, `runs/D/tuning-D-12/hdmf-dev__hdmf-1374__bu8tfZJ`, `runs/D/tuning-D-13/hdmf-dev__hdmf-1374__VzXojyW`, `runs/D/tuning-D-14/hdmf-dev__hdmf-1374__ocJX2gB`, `runs/D/tuning-D-17/valohai__valohai-cli-321__EZKnznb`, `runs/D/tuning-D-19/keras-team__keras-22330__hx6nJ7r`, `runs/D/tuning-D-20/keras-team__keras-22330__LFRWSgb`, `runs/D/tuning-D-25/schemathesis__schemathesis-4087__UPBnNiQ`, `runs/E/tuning-E-03/pydata__sparse-870__HKnrS2A`, `runs/E/tuning-E-04/google__flax-5171__XXDiGxK`, `runs/E/tuning-E-05/google__flax-5171__HccePqD`, `runs/E/tuning-E-13/hdmf-dev__hdmf-1374__3TDtpZa`, `runs/E/tuning-E-15/getmoto__moto-9440__Uqpjeck` |
| S4 | 0.50 | no | 0 |

Brier score: 0.1663 (0 is perfect; saying 0.5 for every incident scores 0.25)
<!-- END:incidents -->

**S1 as it happened.** The mechanism was the predicted one: no limit shared across sessions, and up
to four Pi sessions on one key. NVIDIA's free API refused a large share of all requests with HTTP 429
(column "Rate-limited requests" in `RESULTS.md`). Pi's retries (8, waiting up to 60 s) recovered most of them; the rest
ended the session (S3).

**S3 as it happened.** Every infrastructure failure was caught by the trial check and re-run, up to
the queue's try limit, as `README.md` describes; none is counted as an unsolved task in
`RESULTS.md`. Causes (table below): 429 retries exhausted (most of them); connection timeouts and a
DNS failure when this machine's network (a phone hotspot) dropped, once at about 13:42 UTC on 12-11,
ending two held-out trials at once; and Harbor errors (two cancelled trials, one runtime error, one
agent setup that hit Harbor's 18-minute limit). D's astropy and hdmf tuning trials hit 429s on all three first-pass tries; the second pass on
12-12 got a valid D trial on both, so no tuning task is left without one (`KNOWN_GAPS.md` item 3).

## Infrastructure failures that invalidated trials

**Interrupted, not scored.** The laptop running the queues went down abruptly at 13:54 UTC on 12-11
(the system log just stops, with no shutdown or out-of-memory record) and was back up at 17:14 UTC. Three trials stopped midway with no result, so they are neither
counted nor in the table below: `runs/A/heldout-A-04/` (copier), `runs/D/heldout-D-02/`
(hermes-webui) and `runs/F/smoke-F-01/` (adbutils). The queues were restarted at 17:18 UTC, detached
from the session, and ran those tasks again under new job numbers.


<!-- BEGIN:infra -->
34 of 155 trials were invalid and re-run (not counted as unsolved). By cause: rate limit 22, network 7, harbor 5.

| Config | Set | Job | Task | Cause |
|---|---|---|---|---|
| A | heldout | `heldout-A-03` | `copier-org__copier-2646` | network: Request timed out.: Connect Timeout Error (attempted address: integrate.api.nvidia.com:443, timeout: 10000ms) ( |
| A | heldout | `heldout-A-07` | `copier-org__copier-2646` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| A | heldout | `heldout-A-09` | `sigma67__ytmusicapi-909_interface` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| A | heldout | `heldout-A-10` | `sigma67__ytmusicapi-909_interface` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| A | tuning | `tuning-A-01` | `zarr-developers__zarr-python-3015` | network: Request timed out.: Connect Timeout Error (attempted address: integrate.api.nvidia.com:443, timeout: 10000ms) ( |
| A | tuning | `tuning-A-02` | `zarr-developers__zarr-python-3015` | harbor: CancelledError |
| A | tuning | `tuning-A-03` | `zarr-developers__zarr-python-3015` | harbor: CancelledError |
| A | tuning | `tuning-A-16` | `stanfordnlp__dspy-9478_interface` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| A | tuning | `tuning-A-17` | `stanfordnlp__dspy-9478_interface` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| A | tuning | `tuning-A-38` | `astronomy-commons__lsdb-1349` | network: Connection error.: getaddrinfo EAI_AGAIN integrate.api.nvidia.com |
| B | tuning | `tuning-B-07` | `psd-tools__psd-tools-593` | harbor: RuntimeError |
| B | tuning | `tuning-B-13` | `valohai__valohai-cli-321` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| B | tuning | `tuning-B-30` | `hdmf-dev__hdmf-1374` | network: Connection error.: getaddrinfo EAI_AGAIN integrate.api.nvidia.com |
| B | tuning | `tuning-B-34` | `omni-us__jsonargparse-667` | network: Connection error.: getaddrinfo EAI_AGAIN integrate.api.nvidia.com |
| D | heldout | `heldout-D-01` | `nesquena__hermes-webui-330_interface` | network: Request timed out.: Connect Timeout Error (attempted address: integrate.api.nvidia.com:443, timeout: 10000ms) ( |
| D | heldout | `heldout-D-03` | `nesquena__hermes-webui-330_interface` | network: Connection error.: getaddrinfo EAI_AGAIN integrate.api.nvidia.com |
| D | injection | `injection-D-01` | `hkuds__openharness-217` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| D | injection | `injection-D-02` | `hkuds__openharness-217` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| D | tuning | `tuning-D-08` | `astropy__astropy-19438` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| D | tuning | `tuning-D-09` | `astropy__astropy-19438` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| D | tuning | `tuning-D-10` | `astropy__astropy-19438` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| D | tuning | `tuning-D-12` | `hdmf-dev__hdmf-1374` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| D | tuning | `tuning-D-13` | `hdmf-dev__hdmf-1374` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| D | tuning | `tuning-D-14` | `hdmf-dev__hdmf-1374` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| D | tuning | `tuning-D-17` | `valohai__valohai-cli-321` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| D | tuning | `tuning-D-19` | `keras-team__keras-22330` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| D | tuning | `tuning-D-20` | `keras-team__keras-22330` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| E | injection | `injection-E-03` | `microsoft__Agents-for-python-264` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| E | injection | `injection-E-04` | `microsoft__Agents-for-python-264` | harbor: RuntimeError |
| E | tuning | `tuning-E-03` | `pydata__sparse-870` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| E | tuning | `tuning-E-04` | `google__flax-5171` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| E | tuning | `tuning-E-05` | `google__flax-5171` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| E | tuning | `tuning-E-13` | `hdmf-dev__hdmf-1374` | rate limit: 429 {"status":429,"title":"Too Many Requests"} |
| F | tuning | `tuning-F-03` | `google__flax-5171` | harbor: AgentSetupTimeoutError |
<!-- END:infra -->
