# Design

**Platform.** Pi 1.8.0 (`@earendil-works/pi-coding-agent`) through Harbor 0.28.0, agent adapter
`harbor_ext.routed_pi:RoutedPi`: Harbor's Pi agent plus installing this plugin and passing the
`ROUTER_*` settings. Graded runs use local Docker and NVIDIA's free API: small tier
`poolside/laguna-xs-2.1`, large tier `nvidia/nemotron-3-ultra-550b-a55b` (`config/pool.json`).
Plugin 0.2.1 and policy 1.2.0 are frozen at tag `frozen-v1`.

## How the plugin routes

The plugin registers a virtual model, `routed/auto`, and selects it at session start
(`plugin/src/index.ts`). Pi calls its `route()` before **every** request; the router answers with a
real model and a thinking level, and Pi builds and sends the request as usual. The plugin registers
no `context` or `before_provider_request` handler, so it never rewrites a prompt (except in a
sub-task, below). Each decision: features from the conversation (`signals.ts`) → engine advice →
policy (`policy.ts`) → one JSONL decision record (`trace.ts`); the reply's usage is then recorded
against the decision's id.

## Engines and their shared interface

`DecisionEngine.advise({features, current, reason, tiers}) → {tier, effort, confidence, rationale}`
(`engines/engine.ts`). An engine only advises and never reads the policy; `ROUTER_ENGINE` swaps
engines without touching the policy. `withTimeout` wraps every engine: on a timeout (6 s), an error
or an unknown tier, the router keeps the current tier with confidence 0.

- **Engine 1, rules, no LLM** (`rules.ts`): rates the task text alone. Over 4,000 characters, three
  or more file names, or words like "race" and "regression" mean large at high effort; anything else
  means small at medium. Reacting to the session is the policy's job.
- **Engine 2, LLM advisor** (`llm-advisor.ts`): asks the cheapest pool model for JSON advice, with
  the tiers, the current signals and the task text (fenced in `<task>` tags, cut to 6,000
  characters). It asks on the first call, every 8 turns and when the signals change, and otherwise
  reuses its last advice. Its calls are logged as `advisor` usage.

## The policy, applied after the engine

In order (`applyPolicy`): (1) the engine's advice sets the tier at the start, and can raise it
mid-task only when the advice itself goes up; (2) an automatic retry stays on the model that just
failed, and side requests such as compaction summaries go to `direct_requests_tier`; (3) step up on 2
failed commands in the last 3 turns, the same file edited 4 times in 8 turns, or 6 turns without
progress; (4) step down after 4 calm turns with tests passing, or when the tier's median latency is
over target; (5) a move down must pay back its lost cache within 6 calls; (6) at most 4 switches per
task; (7) the cost ceiling; (8) the context window; (9) **floors last**, so neither the engine nor the
task text can get below a floor. `POLICY.md` states the rules in plain words.

## Two levels of routing, and what context each gets

| Level | What runs | Context it receives | What it costs |
|---|---|---|---|
| Call | Every agent request | Pi's full conversation, untouched | The request on the chosen model; a switch rebuilds the cache |
| Sub-task | The `delegate` tool starts a child Pi (`--no-session --no-extensions`, routing off, pinned to the chosen model) | Only a written spec (`subtask/spec.ts`): goal, acceptance check, at most 30 files, the last 2,000 characters of the last error, the floors in effect | The child starts with a cold cache; its calls are logged as `subtask` usage |

Why each part of the spec: the child sees none of the conversation, so it needs the goal and a
check that tells it when to stop; the files, so it does not search the repository again; the last
error, so it does not rerun the failing command to find it; the floors, so the minimum tier follows
the work. The limits keep the spec short because every spec token is uncached input for the child.

The engine sees only the spec; the floors also see the parent's task text and touched paths, so a
delegation cannot escape a floor. No agent called `delegate` in a graded run: the level is built and
tested (`plugin/test/subtask.test.ts`, `experiments/container/delegate-check-0940/`) but unused.

## The switch-cost model

Before every decision (`cost/switch-cost.ts`), prices in USD per million tokens:

```
cached = cache warm ? min(prefix, tokens the cache last held) : 0
call   = cached × read + (prefix − cached + new) × fresh + expected_output × output
         fresh = cache-write price (explicit caching, e.g. Anthropic) or input price (automatic, NVIDIA)
stay   = call(current model, its cache state)     switch = call(next model, its cache state)
payback calls = (switch − stay) / (per-call saving with both caches warm)
```

A cache is warm while the time since its last call is under the provider's cache lifetime (`ttlS`,
`config/prices.json`) and no compaction has happened since (`cost/cache-state.ts`). Expected output
is the mean of the last 10 replies. Every record logs `stayUsd`, `switchUsd`, `paybackCalls` and both
cache states; the reply's reported tokens follow in `usage.jsonl`.

**Against reported usage** (`RESULTS.md`, Switches; `scripts/analysis/trace_numbers.py`): over 2,951
routed calls, the estimate for the model that ran was off by 2% at the median, 24% at the 90th
percentile and 366% at most. Of the 224 calls off by more than 30%, 207 cost more than estimated:
NVIDIA read less from cache than assumed. The rest mostly assumed a cold cache that NVIDIA had kept.

**When a switch pays (break-even = `paybackCalls`).** At a 60,000-token prefix and 500 output tokens:

| Move | Stay, next call | Switch, next call | Later calls | Break-even |
|---|---|---|---|---|
| Down, large (warm) → small (cold) | $0.0042 | $0.0037 | $0.0019 | At once: the large model's cache-read price equals the small model's input price ($0.06 per million) |
| Up, small (warm) → large (cold) | $0.0019 | $0.0186 | $0.0042 | Never in money (10× on that call); it is paid for capability |
| The brief's pool (read 0.05×, write 1.25×, one-fifth price) | 3,000 token-equivalents | 15,000 | 600 | About 5 calls: allowed under the 6-call rule, refused above it |

In the runs, all 25 moves down had switch ≤ stay (payback 0), so `no_switch.payback` never fired; it
is shown by unit tests only (`plugin/test/policy.test.ts`, "payback 9 calls"). The 26 moves up onto a
cold large cache cost 5.0 to 10.0 times staying; the 5 onto a warm one 2.2 to 5.7 times.

**Cold caches.** The payback rule holds a move down only while the current cache is warm
(`applyPolicy` step 5, `e.cacheCurrent.warm`). After an idle gap longer than `ttlS` or a compaction
the move goes through, and a sub-task is priced on a fresh `CacheTracker` and takes the engine's tier
with no payback test. A cold cache lets a switch through; it never causes one. No graded run had a
compaction or a move down from a cold cache (0 of 25), so this too rests on unit tests ("cold cache
downward switch is allowed").

## What a switch loses

- **The cache:** on the first call after a switch, the whole prefix is uncached input.
- **Thinking blocks:** Pi drops the other model's thinking blocks, and the plugin counts them
  (`contextLoss.thinkingBlocksDropped`). In D's and E's runs the 25 moves down dropped 1 to 60
  blocks each (645 in all); the 31 moves up dropped none.
- **Formats:** both tiers share one provider and API (`openai-completions`), so tool and reasoning
  formats do not change (`crossProvider: false` on every switch).

## Compaction

Compaction rewrites the prefix. On `session_compact` the plugin marks every cache cold
(`resetAll("compaction")`), so the next estimates price a full prefix and a switch then loses no warm
cache. The summary request goes to `direct_requests_tier` (small) and does not move the session's
model. No graded run reached a compaction, so this is covered by `plugin/test/cache-state.test.ts`
and `router.test.ts` only.

## The mid-run model-change finding, and how it was tested

Does a model change made during a run take effect at the next LLM call? With a virtual model every
request is routed, so it applies to the request it was decided for. Tested twice: (1) a local probe
on 2026-12-07 (`experiments/NOTES.md` (a)): the first request had a decision record and went to the
chosen model; (2) in the Harbor runs, all 56 switches in D's and E's tuning and held-out traces show the new
model in the usage records with the switch decision's id (in 14 of them a request was refused with a
429, by the new model's endpoint). Not tested: `pi.setModel()` on a real model inside a running agent
loop; the plugin does not depend on it.
