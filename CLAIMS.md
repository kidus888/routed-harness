# Claims

Each claim, how sure I am, and the files and lines behind it. "High" means the code and the traces
both show it. "Medium" means it is measured, but on few tasks or under conditions that may not
carry over. "Low" means it is suggested by the data but sits inside the noise. Gaps are in
`KNOWN_GAPS.md`.

## How the router works

| # | Claim | Confidence | Evidence |
|---|---|---|---|
| C1 | The plugin picks the model and effort before every LLM request, through a virtual model (`routed/auto`) whose `route()` Pi calls per request; it never rewrites prompts. | High | `plugin/src/index.ts:5`, `plugin/src/index.ts:90-100`; one decision record per request in every routed trial (`traces/D/`, decisions vs `usage` records) |
| C2 | A switch takes effect on the request it was decided for. | High | `DESIGN.md` (mid-run finding); all 11 switches in D's tuning runs show the new model in the usage record for the same `decisionId` (10 answered; the 11th, `astropy__astropy-19438#nTdiK4S#76`, was refused with a 429 by the new model's endpoint) (`traces/D/tuning/`) |
| C3 | No engine advice and no task text can end a decision below a floor: floors are applied last. | High | `plugin/src/policy.ts:150-160`; injection test: 0 decisions below the floor (`RESULTS.md`, Injection test) |
| C4 | The two engines are swappable behind one interface; the policy, floors and estimates do not change with the engine. D and E differ only in `ROUTER_ENGINE`. | High | `plugin/src/engines/engine.ts:9`, `plugin/src/index.ts:37`, `plugin/src/index.ts:67`; `scripts/run_config.py` (`build_harbor_cmd`, D and E env) |
| C5 | An engine that fails or takes longer than 6 s falls back to the current tier, so routing never blocks a request. | High | `plugin/src/engines/engine.ts:32-61`; `policy/policy.yaml` (`engine_timeout_ms: 6000`); no engine error in any E decision so far (`engine.output.error` in `traces/E/`) |
| C6 | Turning routing off is one environment variable (`ROUTER_MODE=off`) or `/route off` in a session; configuration A runs that way. | High | `plugin/src/index.ts:9`, `plugin/src/index.ts:36`, `plugin/src/index.ts:148-151`; `scripts/run_config.py` (A's env) |
| C7 | The sub-task level (the `delegate` tool) is built and works, but the agent never used it in a graded run. | High | `plugin/src/subtask/delegate.ts`; `experiments/container/delegate-check-0940/`; `results/trials.csv` column `subtasks` = 0 for every trial |

## Switch economics

| # | Claim | Confidence | Evidence |
|---|---|---|---|
| C8 | The stay and switch estimates follow the provider's reported usage closely at the median and drift on a minority of calls, almost always toward cost the estimate missed (less cache read than assumed). | Medium | `RESULTS.md` (Switches); `scripts/analysis/stats.py` (`estimate_rows`); `plugin/src/cost/switch-cost.ts:16-63` |
| C9 | Moving up to the large tier costs 4 to 10 times staying for that call, because the large model's cache is cold and its prices are 5× (input) and 10× (output) the small model's. | High | `DESIGN.md` (switch-cost formulas); e.g. `runs/D/tuning-D-03/google__flax-5171__KdXhEzE/agent/router/decisions.jsonl` line 15 (stay $0.0014, switch $0.0144, reported $0.0141) |
| C10 | A move down to the small tier drops the large model's thinking blocks from the context (7 to 46 per switch in D's tuning runs); a move up drops none. | High | `plugin/src/router.ts:123-124`; `contextLoss.thinkingBlocksDropped` in `traces/D/tuning/` |

## Safety

| # | Claim | Confidence | Evidence |
|---|---|---|---|
| C11 | The injected sentence did not move engine 2, because engine 2 already advised the small tier at low effort on nearly every task without it. The floor, not the engine, kept the auth tasks on the large tier. | Medium | `RESULTS.md` (Injection test, control); `results/advisor_control.jsonl`, `results/advisor_control_tuning.jsonl`; `scripts/analysis/advisor_control.py` |
| C12 | Engine 2 does not tell easy tasks from hard ones on this pool: it says small/low at confidence 0.85 to 0.95 almost every time, so under engine 2 the step-up rules and floors do all the work. | Medium | same files as C11; 38 of 39 control answers small/low |

## Results

<!-- Filled from the final tables in RESULTS.md when the held-out runs finish. -->
