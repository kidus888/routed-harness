# Platform findings (Pi 1.8.0)

Evidence for DESIGN.md. Each finding says how it was established; "source" means read in Pi's
installed code, "run" means observed.

## (a) Does a model change take effect at the next LLM call?

- **Virtual model selected at `session_start` → first request is routed.** Run, 2026-12-07,
  `experiments/loadtest/`: `pi -p "Say hi" -e plugin/src/index.ts --provider anthropic --model
  claude-sonnet-5-5` (isolated `PI_CODING_AGENT_DIR`, keys with no credit so no tool could run).
  `loaded.json` shows Pi started on `anthropic/claude-sonnet-5-5`; the first and only request has a
  decision record (`decisions.jsonl`, reason `user`) and was dispatched to `openai/gpt-6-luna`
  (`usage.jsonl`). So Harbor can start Pi on A's model and the plugin switches to `routed/auto`
  before any call.
- `route()` runs before every request of the virtual model (docs/virtual-models.md), so per-call
  routing does not depend on `pi.setModel()` timing mid-run.
- Still to test (Task 2 probe, needs API credit): `pi.setModel()` on a *physical* model inside
  `turn_end` of a running agent loop.

## (b) Does changing reasoning effort keep the cache?

- Pi's catalog marks `claude-sonnet-5-5` and `gpt-6-luna` with `compat.supportsMidConvoEffort: true`.
  Not yet measured. Until measured, `config/prices.json` prices an effort change on Anthropic as a
  cold switch (`effortBustsCache: true`, conservative) and on OpenAI as warm.

## (c) Does Pi's `usage.input` exclude cached tokens?

- Source: `@earendil-works/pi-ai/dist/api/openai-responses-shared.js:524`: "OpenAI includes cached
  and cache-write tokens in input_tokens, so subtract both." Anthropic reports them separately. So
  for both providers `input + cacheRead + cacheWrite` is the whole prompt, with no overlap. To
  confirm from logs once runs are possible.

## Other

- Pi's catalog has long-context price tiers (e.g. `claude-haiku-5-5` ×5 above 100k prompt tokens;
  OpenAI models ×2 above 272k). The cost model applies them (`ratesFor`, `switch-cost.ts`).
- Pi's catalog lists a cache-write price for newer OpenAI models (`gpt-6-luna` 0.125/M,
  `supportsExplicitPromptCacheMode`). Whether OpenAI bills it under Pi's request mode is to be
  checked against the price sheet and the usage logs.

## Fake-provider runs (experiments/fake/README.md)

Full Pi sessions against a scripted OpenAI-compatible fake with a simulated cache. Confirmed:
per-call routing, step up after 2 failed commands, step down after 4 calm turns with tests
passing, dropped thinking blocks recorded on cross-provider switches, routing off. Two cost-model
bugs found and fixed (partial cache on a model switched back to; pinned estimate biased upward).
