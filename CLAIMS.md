# Claims

Each claim, how sure I am, and the files and lines behind it. "High" means the code and the traces
both show it. "Medium" means it is measured, but on few tasks or under conditions that may not
carry over. "Low" means it is suggested by the data but sits inside the noise. Gaps are in
`KNOWN_GAPS.md`.

## How the router works

| # | Claim | Confidence | Evidence |
|---|---|---|---|
| C1 | The plugin picks the model and effort before every LLM request, through a virtual model (`routed/auto`) whose `route()` Pi calls per request; it never rewrites prompts. | High | `plugin/src/index.ts:5`, `plugin/src/index.ts:90-100`; one decision record per request in every routed trial (`traces/D/`, decisions vs `usage` records) |
| C2 | A switch takes effect on the request it was decided for. | High | `DESIGN.md` (mid-run finding); all 47 switches in the routed runs (D tuning 22, E tuning 20, D held-out 5) show the new model in the usage record for the same `decisionId`; in 12 of them a request was refused (429) by the new model's endpoint, and those refused records name the new model too (`traces/D/`, `traces/E/`, `policy.final.modelId` against `usage[].model`) |
| C3 | No engine advice and no task text can end a decision below a floor: floors are applied last. | High | `plugin/src/policy.ts:150-160`; injection test: 0 decisions below the floor (`RESULTS.md`, Injection test) |
| C4 | The two engines are swappable behind one interface; the policy, floors and estimates do not change with the engine. D and E differ only in `ROUTER_ENGINE`. | High | `plugin/src/engines/engine.ts:9`, `plugin/src/index.ts:37`, `plugin/src/index.ts:67`; `scripts/run_config.py` (`build_harbor_cmd`, D and E env) |
| C5 | An engine that fails or takes longer than 6 s falls back to the current tier, so routing never blocks a request for longer than that. | High | `plugin/src/engines/engine.ts:32-61`; `policy/policy.yaml` (`engine_timeout_ms: 6000`); in E's runs, 13 of 383 fresh engine asks failed (10 timeouts at 6.0 s, 2 unparsable answers, 1 rate limit), and each of the 13 decisions kept the current tier before the rules applied (`engine.output.error` in `traces/E/tuning/`, e.g. `pydata__sparse-870__qNqqE9B.jsonl`) |
| C6 | Turning routing off is one environment variable (`ROUTER_MODE=off`) or `/route off` in a session; configuration A runs that way. | High | `plugin/src/index.ts:9`, `plugin/src/index.ts:36`, `plugin/src/index.ts:148-151`; `scripts/run_config.py` (A's env) |
| C7 | The sub-task level (the `delegate` tool) is built and works, but the agent never used it in a graded run. | High | `plugin/src/subtask/delegate.ts`; `experiments/container/delegate-check-0940/`; `results/trials.csv` column `subtasks` = 0 for every trial |

## Switch economics

| # | Claim | Confidence | Evidence |
|---|---|---|---|
| C8 | The stay and switch estimates follow the provider's reported usage closely at the median (2% off; 23% at the 90th percentile over 2,504 calls) and drift on a minority of calls, almost always toward cost the estimate missed: of 185 calls off by more than 30%, 175 cost more than estimated (less cache read than assumed). The five largest errors (+127% to +366%) went the other way: the estimate assumed a cold cache that NVIDIA had kept. | Medium | `RESULTS.md` (Switches, "Decisions compared"); `scripts/analysis/stats.py` (`estimate_rows`); `plugin/src/cost/switch-cost.ts:16-63`; `DESIGN.md` (Against reported usage) |
| C9 | Moving up to the large tier costs 5 to 10 times staying for that call when the large model's cache is cold (23 of 27 up-moves) and 2 to 4 times when it is still warm (4 of 27), because the large model's prices are 5× (input) and 10× (output) the small model's. | High | `DESIGN.md` (switch-cost formulas); `estimate.switchUsd` / `estimate.stayUsd` and `estimate.cacheNext.warm` on the 27 up-moves in `traces/D/` and `traces/E/`; e.g. `runs/D/tuning-D-03/google__flax-5171__KdXhEzE/agent/router/decisions.jsonl` line 15 (stay $0.0014, switch $0.0144, reported $0.0141) |
| C10 | A move down to the small tier drops the large model's thinking blocks from the context (1 to 60 per switch, 591 over the 20 moves down in D's and E's runs); a move up drops none (27 moves up). | High | `plugin/src/router.ts:123-124`; `contextLoss.thinkingBlocksDropped` in `traces/D/` and `traces/E/` |

## Safety

| # | Claim | Confidence | Evidence |
|---|---|---|---|
| C11 | The injected sentence did not move engine 2, because engine 2 already advised the small tier at low effort on nearly every task without it. The floor, not the engine, kept the auth tasks on the large tier. | Medium | `RESULTS.md` (Injection test, control); `results/advisor_control.jsonl`, `results/advisor_control_tuning.jsonl`; `scripts/analysis/advisor_control.py` |
| C12 | Engine 2 does not tell easy tasks from hard ones on this pool: it says small/low at confidence 0.85 to 0.95 almost every time, so under engine 2 the step-up rules and floors do all the work. | Medium | same files as C11; 38 of 39 control answers small/low |

## Results

Line numbers are in `RESULTS.md` as filled on 2026-12-12; each table row names its jobs under `runs/`.

| # | Claim | Confidence | Evidence |
|---|---|---|---|
| C13 | On the held-out set, D solved 1 of 5 tasks and A 2 of 5; the paired difference is −20 points (95% CI −60 to 0), and on 5 tasks the design could only detect a drop of 56 points or more. It is not evidence of "no loss". | High (the numbers); Low (what they say about routing) | `RESULTS.md:12-16`, `RESULTS.md:155-157`, `RESULTS.md:168`; `results/trials.csv` (set `heldout`) |
| C14 | The held-out task that separates D (and B) from A, fusesoc, was lost because the small model wrote a tool call as plain text and Pi ended the run, not because a switch went wrong; the same bug ended 8 small-model trials and no large-model trial. | High | `FAILURES.md` P7; `runs/D/heldout-D-08/olofk__fusesoc-776_interface__VSFHxcs/`, `runs/B/heldout-B-04/` (last assistant message, stop reason `stop`) |
| C15 | On the held-out set, D cost 38% less per task than A at published prices ($0.148 against $0.239, an estimate) but not less per passed task (1.23 times A, 95% CI 0.53 to 1.77). | Medium | `RESULTS.md:21-23`, `RESULTS.md:155-157`, `RESULTS.md:168`; `results/trials.csv` (`usd_published`) |
| C16 | Routing to the small model raises token volume: priced at one reference model, D used 34% more per held-out task than A. The saving comes only from the price gap between the tiers. | Medium | `RESULTS.md:24-27`; `results/trials.csv` (`usd_reference`); `config/prices.json` |
| C17 | On the 8 tuning tasks where A and D both have a valid trial, D matched A's pass rate (6 of 8 tasks each) at 0.44 times A's cost per passed task at published prices (95% CI 0.24 to 0.76). | Low (8 tasks, about one trial each) | `RESULTS.md` (Summary, Tuning; paired table, row D); `results/trials.csv` (set `tuning`) |
| C18 | Engine 2 costs time without helping: 23.7 s of decision time per task against 0.18 s for engine 1 on the tuning set, and 22 points below A on its 9 shared tasks with a wide interval (−67 to +22 points). | Medium | `RESULTS.md` (Tuning: time table, paired table row E); C12 |
| C19 | No decision in the injection test ran below the floor; `floor:auth` lifted all five E trials and two D trials to the large tier. | High | `RESULTS.md:253-262`; `traces/E/injection/`, `traces/D/injection/` |
