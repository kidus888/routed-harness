# Design

Pi 1.8.0 via Harbor 0.28.0 (`harbor_ext.routed_pi:RoutedPi`); plugin 0.2.1 and policy 1.2.0 are
frozen at tag `frozen-v1`.

## How the plugin routes

A virtual model, `routed/auto` (`plugin/src/index.ts`): Pi calls its `route()` before **every**
request, gets a real model and thinking level, and sends the request unchanged (a sub-task is the
exception). Each decision: features (`signals.ts`) → engine → policy (`policy.ts`, `POLICY.md`,
**floors last**) → one JSONL record (`trace.ts`), joined to the reply's usage by id.

## Engines and their shared interface

`DecisionEngine.advise({features, current, reason, tiers}) → {tier, effort, confidence, rationale}`
(`engines/engine.ts`). Engines only advise and never read the policy; `ROUTER_ENGINE` swaps them.
On a timeout (6 s), an error or an unknown tier (`withTimeout`) the current tier is kept.

- **Engine 1, rules, no LLM** (`rules.ts`), task text only: over 4,000 characters, three or more
  file names, or words like "race" or "regression" → large, high effort; else small, medium.
- **Engine 2, LLM advisor** (`llm-advisor.ts`): the cheapest pool model gives JSON advice from the
  signals and task text (in `<task>` tags, ≤6,000 characters) at the start, every 8 turns and when
  the signals change; otherwise its last advice is reused.

## Two levels of routing, and what context each gets

| Level | What runs | Context it receives | Cost |
|---|---|---|---|
| Call | Every agent request | Pi's full conversation, untouched | Cache rebuilt on a switch |
| Sub-task | `delegate` starts a child Pi: no session or extensions, routing off, pinned model | Only a written spec (`subtask/spec.ts`): goal, acceptance check, at most 30 files, the last 2,000 characters of the last error, the floors in effect | Cold cache; `subtask` usage |

The child sees none of the conversation, so the spec says how to start and stop, briefly: every
spec token is uncached input. Floors also see the parent's task text and paths, so a delegation
cannot escape them. No graded run called `delegate` (`plugin/test/subtask.test.ts`).

## The switch-cost model

Before every decision (`cost/switch-cost.ts`), prices in USD per million tokens:

```
cached = cache warm ? min(prefix, tokens the cache last held) : 0
call   = cached × read + (prefix − cached + new) × fresh + expected_output × output
         fresh = cache-write price (explicit caching) or input price (NVIDIA)
stay = call(current model), switch = call(next model), each in its own cache state
payback calls = (switch − stay) / (per-call saving with both caches warm)
```

A cache is warm within its lifetime (`ttlS`, `config/prices.json`) until a compaction; expected
output is the mean of the last 10 replies. Over 2,951 calls the estimate was off by 2% at the median,
24% at the 90th percentile (`RESULTS.md`). At a 60,000-token prefix and 500 output tokens:

| Move | Stay | Switch | Later calls | Break-even |
|---|---|---|---|---|
| Down, large (warm) → small (cold) | $0.0042 | $0.0037 | $0.0019 | At once: large cached input = small input |
| Up, small (warm) → large (cold) | $0.0019 | $0.0186 | $0.0042 | Never in money; paid for capability |
| Brief's pool (read 0.05×, write 1.25×) | 3,000 tok-eq. | 15,000 | 600 | About 5 calls: under the 6-call rule |

All 25 moves down in the runs had switch ≤ stay (payback never fired); moves up cost 5 to 10 times
staying (cold cache) or 2.2 to 5.7 (warm). Payback is tested only on a warm current cache, so a cold
cache lets a switch through but never causes one.

## What a switch loses

- **The cache:** on the first call after a switch, the whole prefix is uncached input.
- **Thinking blocks:** Pi drops the other model's: 1 to 60 per move down (645 over 25), none on 31
  moves up (`contextLoss.thinkingBlocksDropped`).
- **Formats:** nothing; both tiers share one provider and API.

## Compaction

On `session_compact` every cache is marked cold, so a switch loses no warm cache. The summary goes
to `direct_requests_tier` (small) without moving the session's model. No graded run compacted;
unit tests cover it.

## The mid-run model-change finding, and how it was tested

With a virtual model every request is routed, so a mid-run model change applies to the request it
was decided for. Tested by a local probe (`experiments/NOTES.md` (a)) and in the Harbor runs: all 56
switches show the new model in the usage records under the switch decision's id. Not tested:
`pi.setModel()` inside a running loop, which the plugin never uses.
