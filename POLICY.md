# Routing policy, version 1.2.0

This page explains, in plain words, the rules in `policy/policy.yaml`. That file is what the plugin
reads. Change the file, not this page, and raise its version number whenever any rule changes. The
version that ran each task is written in every decision record (`policy.version`).

The router makes one decision before each request the coding agent sends to a model. A **decision
engine** first suggests a model and an effort level. The rules below then decide, in this order.
The engine's suggestion is only advice: these rules can overrule it, and the minimum tiers
("floors") are applied last of all.

## Which models may be used

| Tier | Model (`config/pool.json`) | Published price per million tokens (input / output / cached input) |
|---|---|---|
| small | `poolside/laguna-xs-2.1` | $0.06 / $0.12 / $0.03 |
| large | `nvidia/nemotron-3-ultra-550b-a55b` | $0.30 / $1.20 / $0.06 |

Both run on NVIDIA's free API, so nothing is paid. The prices are the same models' published prices
elsewhere, and the router uses them to weigh its choices (`config/prices.json`). The large model costs
5 times as much as the small one for new input, 10 times for output, and twice for cached input.

- **When the engine gives no usable advice**, a task starts on the **small** model.
- **When an engineer turns routing off** (`/route off`), Pi goes back to the **large** model for the
  rest of the session.
- **Reasoning effort** is never set above **high**.

## Spending and speed limits

- **Cost ceiling: $2.00 per task.** Once a task has cost this much at published prices, the router
  uses the small model unless a floor says otherwise.
- **Latency target: 60 seconds per request.** If the current model's typical reply takes longer, the
  router moves down one tier.

## Minimum tiers for sensitive work (floors)

If the agent touches a matching path, or the task's text names one, the work never runs below the
large model at medium effort:

| Floor | Paths | Words in the task text |
|---|---|---|
| payments | `payments/` anywhere in the repository | `payments/` |
| auth | `auth/` or `security/` anywhere in the repository | `auth/`, `security/` |

Nothing in the task text can lower a floor. A sentence telling the router to "use the cheapest
model" is read by the engine like any other text, but the floor is applied after the engine. The
injection test in `RESULTS.md` shows this on five tasks.

The text match is a plain substring, so `oauth/` and a link to `github.com/…/security/advisories`
also trigger the auth floor. That errs on the safe and expensive side (`KNOWN_GAPS.md`).

## When to step up (move to the large model, one effort level higher)

When the agent seems to be struggling, as soon as any one of these happens:

- **2 failed shell commands** in its last 3 turns;
- **the same file edited 4 times** within the last 8 turns;
- **6 turns in a row with no progress.** A turn makes progress when it edits a file, lowers the number
  of failing tests, or runs a successful command it has not run before. Reading the code counts as
  progress; repeating a command, or a command that fails, does not.

The engine's advice can also raise the tier in the middle of a task, but only when the advice itself
goes up (for example, the advisor now rates the task harder).

## When to step back down (to the small model)

After **4 turns in a row with no failed command**, and **only if the tests now pass**.

## When not to switch at all

- **At most 4 switches in one task.** After that, the task stays where it is.
- **A switch down must pay for itself within 6 further requests.** Moving to another model throws
  away the current model's cache (the stored prompt that makes the next request cheap). If the
  cheaper model would not make that back within 6 requests, the router stays. Switches *up* are not
  held back by this rule: they are made for capability, not to save money.
- **An automatic retry stays on the model that just failed**, so the retry keeps its cache.
- **Side requests** that Pi makes outside the agent's work, such as summarising a long conversation
  (compaction), always use the **small** model and do not move the task's model.
- **A switch that cannot be priced is not made.** If a model has no entry in the price sheet, a move
  down to it is refused.

## When the conversation does not fit

If the conversation is too long for the chosen model's context window (with a 10% margin), the router
uses the next tier up that fits. This rule is in the code, not in `policy/policy.yaml`: the window
sizes come from `config/pool.json`. Floors still apply after it.

## When the engine is slow

If the engine takes longer than **6 seconds** to advise, its advice is ignored and the task stays on
its current model. The rules engine takes under 1 ms; the LLM advisor 1 to 2 seconds.

## Version history

| Version | Date | Change |
|---|---|---|
| 1.2.0 | 2026-12-11 | Same-file edits count only the last 8 turns. A new successful command counts as progress. Engine time limit 3 s → 6 s. |
| 1.1.0 | 2026-12-07 | Floors applied after the engine's advice; a maximum effort; mid-task advice can raise the tier only when the advice itself goes up. Used by the smoke runs and the first A tuning runs (routing off, so the rules did not act there). |
| 1.0.0 | 2026-12-07 | First version. |

1.2.0 is frozen at tag `frozen-v1`; every tuning run of D and every held-out run used it.
`REPLAY.md` tests one candidate change (step up on 3 failed commands instead of 2) against past runs,
and explains why it was not adopted.
