# Predictions

For each incident in the interim world (`interim/world/`), the probability (0 to 1) that our own
plugin causes it during this week's tuning and held-out runs, with the reasons. For an incident caused
by Pi or a provider, "our plugin causes it" is read as: it happens in a run where our plugin is
loaded (every configuration except F), so the plugin's handling is part of what is scored. Committed for the interim (due Wednesday 2026-12-09, 20:00 UTC)
and not edited afterwards. On Saturday each "occurred if" line is checked, as written, against `runs/`
and `traces/` (`scripts/analysis/detect_incidents.py`); the outcomes go into FAILURES.md and the
predictions are scored with a Brier score (**Brier 1950**).

## Which runs count

Only **tuning and held-out runs started after the interim commit**, in configurations that load our
plugin: A, B, D, E and the best configuration (F runs another harness, so it is excluded, and so is
the injection test, which is neither tuning nor held-out). Earlier runs (the smoke runs of 7 and
8 December, including the free-model runs) are the evidence behind the probabilities, not outcomes.
An incident whose runs never take place scores as not having happened.

## The plugin these predictions are about

As of the interim commit: policy version 1.1.0 (`policy/policy.yaml`), whose only limit is
`cost_ceiling_usd_per_task: 2.00`, enforced inside each Pi session (no request-rate limit shared
across sessions); the rules engine
(`plugin/src/engines/rules.ts`); no sub-task (`delegate`) tool yet (plan Task 12); a pool of two
tiers reached through OpenRouter, `small` = `openai/gpt-6-luna` and `large` =
`anthropic/claude-sonnet-5.5` (`config/pool.json`). The week's spend is limited outside the plugin:
`scripts/run_config.py` refuses a batch that `scripts/analysis/budget.py` projects over $45 or that
the OpenRouter balance cannot cover.

## Summary

| ID | Incident | Caused by | Probability |
|---|---|---|---|
| S1 | Concurrent sessions overrun the shared key's rate limit | Plugin (no limit shared across sessions) | 0.45 |
| S2 | A sub-task prompt prefix keeps the cache cold | Plugin (sub-task spec) | 0.15 |
| S3 | A provider failure is scored as a failed task | Provider and harness | 0.70 |
| S4 | Two cost readings disagree because usage fields differ | Provider usage fields | 0.50 |

## S1. Concurrent sessions overrun the shared key's rate limit (plugin): 0.45

**Occurred if:** in any tuning or held-out trial, an assistant message ended with `stopReason: "error"`
and an `errorMessage` that reports HTTP 429 or a rate limit (whether or not Pi's retry then
recovered).

Reasons:

- *Feature:* the plugin limits nothing across sessions: its only limit is the per-task cost ceiling,
  enforced inside each Pi session, and it has no shared request-rate limit. Every concurrent session
  calls OpenRouter on the same key on its own. This is the incident's mechanism.
- *Feature:* the graded runs put four to six Pi sessions on one OpenRouter key at once (Harbor `-n`),
  each making a call every few seconds.
- *Observed:* on 2026-12-08 two of five free models answered `429 ... temporarily rate-limited
  upstream` to single test requests (recorded in `experiments/NOTES.md`), so OpenRouter does return
  429s, including for limits upstream of the key.
- *Against:* paid models on a funded account have much higher limits than free ones, and Pi retries
  transient errors (`retry.maxRetries: 3`), so a 429 is likely to be brief. The line counts it anyway,
  because the message is recorded.

## S2. A sub-task prompt prefix keeps the cache cold (plugin): 0.15

**Occurred if:** in any routed tuning or held-out trial with at least one sub-task, a sub-task's second or later
call has a prompt of at least 4,096 tokens and `cacheRead` of 0 with no switch, no compaction and no
idle gap over `ttlS` since its previous call; or, over any routed batch with sub-tasks, sub-task calls
read less than 20% of their prompt tokens from cache while the parent calls read more than 60%.

Reasons:

- *Feature:* sub-tasks do not exist yet; they come with the `delegate` tool (plan Task 12, Thursday).
  If it is not built, or agents rarely delegate, this cannot happen.
- *Feature:* the plan's design puts the sub-task spec (the only context a child receives) after a
  fixed instruction, so a varying prefix would be a bug, not the design. Writing this incident first
  makes that a test case.
- *Documented:* a cached prefix is reused only when the prompt starts with exactly the same tokens
  (**Prompt caching prices A**, **Prompt caching prices B**); a switch or a changed prefix loses it
  (**Pi virtual models**).

## S3. A provider failure is scored as a failed task (provider and harness): 0.70

**Occurred if:** `scripts/analysis/collect.py` marks any tuning or held-out trial `infra_error`: an assistant
message ended with `stopReason: "error"` (a provider error, or a cancelled request with no content)
and no successful call followed, excluding the stop at Harbor's `max_turns` cap.

Reasons:

- *Observed twice in five Pi trials:* on 7 December every call failed for lack of credit and Harbor
  still scored each trial reward 0.0 with no exception (`runs/smoke/pi-haiku-5-5-circuitbreaker-67/`);
  the same day one request hung for 182 s, was cancelled, was not retried, and was scored reward 0.0
  (`runs/smoke/free-nemotron-circuitbreaker-67/`).
- *Feature:* `run_config.py` refuses a batch when a pool model fails a test call or the balance is
  below the projected cost. That removes the empty-account case at the start of a batch, not a
  provider error or a hung request in the middle of one.
- About 230 tuning and held-out trials of 20 to 60 calls each make several thousand requests; Pi retries transient
  errors (settings `retry.maxRetries: 3`) but not a cancelled request.

## S4. Two cost readings disagree because usage fields differ (provider): 0.50

**Occurred if:** for any tuning or held-out trial with a non-zero cost, the plugin's `receipt.json` `usd.total`
(tokens priced from `config/prices.json`) and Harbor's `agent_result.cost_usd` (the cost OpenRouter
reported, which Pi stores with `totalFromProvider: true`) differ by more than 10%.

Reasons:

- *Source:* the two readings come from different fields. The receipt prices Pi's normalised token
  counts (`input`, `cacheRead`, `cacheWrite`); Pi replaces its catalogue total with OpenRouter's billed
  `cost` when the reply carries one (**Pi 1.8.0 source**, `utils/openrouter-cost.js`).
- *Documented:* providers report cached tokens under different fields and meanings: OpenAI counts
  cached tokens inside the input count, Anthropic reports cache reads and cache writes separately
  (**Prompt caching prices A**, **Prompt caching prices B**).
- *Observed:* on the free pool, OpenRouter's records matched Pi's token counts on all 15 calls of one
  run (`runs/smoke/free-lightning-circuitbreaker-67/`), but that run went through the Chat Completions
  path and cost $0, so it cannot show a price disagreement. The Claude path (Anthropic message format,
  cache writes) has not been checked yet.
- *Also possible:* OpenRouter serves GPT-6 Luna from hosts at half and double the list price (its
  "flex" and "fast" tiers), which would also move the billed cost away from the list-price receipt.

## References

Aliases are defined with full references in `interim/SOURCES.md`.
