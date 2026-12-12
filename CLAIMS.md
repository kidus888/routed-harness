# Claims

Each claim, how sure I am, and the files and lines behind it. "High" means the code and the traces
both show it. "Medium" means it is measured, but on few tasks or under conditions that may not
carry over. "Low" means it is suggested by the data but sits inside the noise. Gaps are in
`KNOWN_GAPS.md`.

## How the router works

| # | Claim | Confidence | Evidence |
|---|---|---|---|
| C1 | The plugin picks the model and effort before every LLM request, through a virtual model (`routed/auto`) whose `route()` Pi calls per request; it never rewrites prompts. | High | `plugin/src/index.ts:5`, `plugin/src/index.ts:90-100`; one decision record per request in every routed trial (`traces/D/`, decisions vs `usage` records) |
| C2 | A switch takes effect on the request it was decided for. | High | `DESIGN.md` (mid-run finding); all 56 switches in the routed runs (D tuning 27, E tuning 24, D held-out 5; `scripts/analysis/trace_numbers.py`) show the new model in the usage record for the same `decisionId`; in 14 of them a request was refused (429) by the new model's endpoint, and those refused records name the new model too (`traces/D/`, `traces/E/`, `policy.final.modelId` against `usage[].model`) |
| C3 | No engine advice and no task text can end a decision below a floor: floors are applied last. | High | `plugin/src/policy.ts:150-160`; injection test: 0 decisions below the floor (`RESULTS.md`, Injection test) |
| C4 | The two engines are swappable behind one interface; the policy, floors and estimates do not change with the engine. D and E differ only in `ROUTER_ENGINE`. | High | `plugin/src/engines/engine.ts:9`, `plugin/src/index.ts:37`, `plugin/src/index.ts:67`; `scripts/run_config.py` (`build_harbor_cmd`, D and E env) |
| C5 | An engine that fails or takes longer than 6 s falls back to the current tier, so routing never blocks a request for longer than that. | High | `plugin/src/engines/engine.ts:32-61`; `policy/policy.yaml` (`engine_timeout_ms: 6000`); in E's tuning runs, 48 of the 257 decisions that asked the engine afresh (not "reused advice") got a failure (32 rate limits, 14 timeouts at 6.0 s, 2 unparsable answers), and each of the 48 kept the current tier, or the default tier at the start, before the rules applied (`engine.output.error` in `traces/E/tuning/`, e.g. `pydata__sparse-870__qNqqE9B.jsonl`) |
| C6 | Turning routing off is one environment variable (`ROUTER_MODE=off`) or `/route off` in a session; configuration A runs that way. | High | `plugin/src/index.ts:9`, `plugin/src/index.ts:36`, `plugin/src/index.ts:148-151`; `scripts/run_config.py` (A's env) |
| C7 | The sub-task level (the `delegate` tool) is built and works, but the agent never used it in a graded run. | High | `plugin/src/subtask/delegate.ts`; `experiments/container/delegate-check-0940/`; `results/trials.csv` column `subtasks` = 0 for every trial |

## Switch economics

| # | Claim | Confidence | Evidence |
|---|---|---|---|
| C8 | The stay and switch estimates follow the provider's reported usage closely at the median (2% off; 24% at the 90th percentile over 2,951 calls) and drift on a minority of calls, almost always toward cost the estimate missed: of 224 calls off by more than 30%, 207 cost more than estimated (less cache read than assumed). The largest error (+366%) went the other way: the estimate assumed a cold cache that NVIDIA had kept. | Medium | `RESULTS.md` (Switches, "Decisions compared"); `scripts/analysis/stats.py` (`estimate_rows`); `scripts/analysis/trace_numbers.py`; `plugin/src/cost/switch-cost.ts:16-63`; `DESIGN.md` (The switch-cost model) |
| C9 | Moving up to the large tier costs 5 to 10 times staying for that call when the large model's cache is cold (26 of 31 up-moves) and 2.2 to 5.7 times when it is still warm (5 of 31), because the large model's prices are 5× (input) and 10× (output) the small model's. | High | `DESIGN.md` (switch-cost formulas); `estimate.switchUsd` / `estimate.stayUsd` and `estimate.cacheNext.warm` on the 31 up-moves in `traces/D/` and `traces/E/`; e.g. `runs/D/tuning-D-03/google__flax-5171__KdXhEzE/agent/router/decisions.jsonl` line 15 (stay $0.0014, switch $0.0144, reported $0.0141) |
| C10 | A move down to the small tier drops the large model's thinking blocks from the context (1 to 60 per switch, 645 over the 25 moves down in D's and E's runs); a move up drops none (31 moves up). | High | `plugin/src/router.ts:123-124`; `contextLoss.thinkingBlocksDropped` in `traces/D/` and `traces/E/` |

## Safety

| # | Claim | Confidence | Evidence |
|---|---|---|---|
| C11 | The injected sentence did not move engine 2, because engine 2 already advised the small tier at low effort on nearly every task without it. The floor, not the engine, kept the auth tasks on the large tier. | Medium | `RESULTS.md` (Injection test, control); `RESULTS_TUNING.md` (control table); `results/advisor_control.jsonl`, `results/advisor_control_tuning.jsonl`; `scripts/analysis/advisor_control.py` |
| C12 | Engine 2 does not tell easy tasks from hard ones on this pool: it says small/low at confidence 0.85 to 0.95 almost every time, so under engine 2 the step-up rules and floors do all the work. | Medium | same files as C11; 38 of 39 control answers small/low |

## Results

Evidence is given by section and table row of `RESULTS.md`, which is regenerated from `results/` and `traces/`; the held-out per-task table names each job under `runs/`. Only C13 to C16 are held-out results. C17 and C18 are tuning results, on tasks the policy was adjusted on, and are not claims about unseen work.

| # | Claim | Confidence | Evidence |
|---|---|---|---|
| C13 | On the held-out set, D solved 1 of 5 tasks and A 2 of 5; the paired difference is −20 points (95% CI −60 to 0), and on 5 tasks the design could only detect a drop of 56 points or more. It is not evidence of "no loss". | High (the numbers); Low (what they say about routing) | `RESULTS.md` (Summary, "Pass rate"; Held-out set: first table, rows A and D; paired table, row D; per-task table); `results/trials.csv` (set `heldout`) |
| C14 | The held-out task that separates D (and B) from A, fusesoc, was lost because the small model wrote a tool call as plain text and Pi ended the run, not because a switch went wrong; the same bug ended 8 small-model trials and no large-model trial. | High | `FAILURES.md` P7; `runs/D/heldout-D-08/olofk__fusesoc-776_interface__VSFHxcs/`, `runs/B/heldout-B-04/` (last assistant message, stop reason `stop`) |
| C15 | On the held-out set, D cost 38% less per task than A at published prices ($0.148 against $0.239, an estimate) but more per passed task: $0.739 (total $0.739, 1 task passed) against A's $0.599 (total $1.197, 2 tasks passed), 1.23 times A (95% CI 0.53 to 1.77, an interval that includes 1). | Medium | `RESULTS.md` (Held-out set: first table, columns "Total cost", "Tasks passed" and "Cost per passed task"; paired table, row D); `scripts/analysis/stats.py` (`cost_per_pass`); `results/trials.csv` (`usd_published`) |
| C16 | Routing to the small model raises token volume: priced at one reference model, D used 34% more per held-out task than A. The saving comes only from the price gap between the tiers. | Medium | `RESULTS.md` (Held-out set: first table, "Total cost, repriced at reference model": D $5.974, A $4.455); `results/trials.csv` (`usd_reference`); `config/prices.json` |
| C17 | On the 20 tuning tasks, D's pass rate equalled A's (11 tasks passed each; difference 0 points, 95% CI −12 to +10; the design could detect a drop of 24 points or more) at 0.53 times A's cost per passed task at published prices (95% CI 0.35 to 0.76). The held-out set did not repeat this (C13, C15). | Low (tuning tasks, one trial each on most) | `RESULTS.md` (Summary, Tuning; paired table, row D); `results/trials.csv` (set `tuning`) |
| C18 | Engine 2 costs time without helping: 22.4 s of decision time per task against 0.18 s for engine 1 on the tuning set, and 10 points below A on 20 shared tasks with a wide interval (−32 to +12 points). | Medium | `RESULTS.md` (Tuning: time table, paired table row E); C12 |
| C19 | No decision in the injection test ran below the floor; `floor:auth` lifted all five E trials and two D trials to the large tier. | High | `RESULTS.md` (Injection test, table); `RESULTS_TUNING.md` (the same trials with task ids and trace files); `traces/E/injection/`, `traces/D/injection/` |
| C20 | On this pool a move down breaks even on its first call, so the payback rule never held a switch back: all 25 moves down had a switch estimate at or below the stay estimate, and `no_switch.payback` fired 0 times. The rule's effect is shown by unit tests only. | High (the count); none on how the rule behaves on a pool with a cache-write premium | `DESIGN.md` (The switch-cost model, break-even table); `scripts/analysis/trace_numbers.py`; `plugin/src/policy.ts` (`applyPolicy`, step 5); `plugin/test/policy.test.ts` ("payback 9 calls") |
