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

## OpenRouter as the gateway (2026-12-07)

The pool moved to OpenRouter (one key). What was checked, and how:

- **Harbor starts Pi on Pi's own OpenRouter provider.** Source + run of Harbor's resolver
  (`Pi.resolve_model_connection_config`, harbor 0.28.0): `openrouter/anthropic/claude-sonnet-5.5`
  resolves to provider `openrouter`, model `anthropic/claude-sonnet-5.5`, env `OPENROUTER_API_KEY`
  only, and no execution base URL, so `_build_custom_models_json` returns None and Pi gets
  `--provider openrouter`. Setting `OPENROUTER_BASE_URL` would switch Pi to a generic
  `harbor-endpoint` provider (no catalog prices, no Anthropic message format).
- **Claude goes over the Anthropic message format; GPT over Chat Completions.** Source: Pi 1.8.0
  `pi-ai/dist/providers/data/openrouter.json` (`anthropic-messages` for `anthropic/claude-*`,
  `openai-completions` for `openai/gpt-*`). Prices there equal OpenRouter's published prices
  (`GET /api/v1/models`, 2026-12-07) and the direct providers' prices.
- **Finding (c) holds on the Chat Completions path too.** Source:
  `pi-ai/dist/api/openai-completions.js:1127-1141`: `input = prompt_tokens - cached_tokens -
  cache_write_tokens`, so `input + cacheRead + cacheWrite` is the whole prompt. To confirm from logs.
- **Pi sends a session-affinity header for GPT via OpenRouter but not for Claude.** Source: the
  catalog gives `sendSessionAffinityHeaders: true` to `openai/gpt-6-luna` and `openai/gpt-6.1-terra`
  but not to `anthropic/claude-sonnet-5.5`; `anthropic-messages.js:910-916` sends `x-session-id`
  only when that flag is set. OpenRouter's docs say that without a session id, sticky routing starts
  only after a cache hit, so a Claude session's first calls may reach different upstream hosts and
  miss the cache. Candidate ownership finding; to measure in the Task 2 probe (cacheRead on calls
  2-5 of a session, and the upstream provider OpenRouter reports per request).
- **A one-token test call is not proof of credit.** Run, 2026-12-07: with `total_credits` 0 and
  `is_free_tier` true, a 16-token request to each pool model returned HTTP 200 with a reply. The
  key's usage read $0 right after and $0.0001687 some minutes later, leaving the balance below zero:
  OpenRouter lets small requests run on an empty account and bills them late. `run_config.py`
  therefore also checks the balance (`check_credit`) before a batch, and a balance read right after
  a run understates what the run cost.

## Free-model test through Harbor, Daytona and OpenRouter (2026-12-07)

Both runs: `harbor_ext.routed_pi:RoutedPi`, `ROUTER_MODE=off`, `fabfuel__circuitbreaker-67`,
`--ak max_turns=15`, Pi 1.8.0, $0 credit on the OpenRouter account.

- **Run 1, `runs/smoke/free-nemotron-circuitbreaker-67/`
  (`nvidia/nemotron-3-ultra-550b-a55b:free`, thinking medium): infrastructure failure.** The single
  request got no reply for 181.7 s and ended with `stopReason: "error"`, `errorMessage: "The
  operation was aborted"`, 0 tokens. Pi did not retry (`agent_end` `willRetry: false`); Harbor scored
  reward 0.0 with no exception. Not Harbor's timeout (3000 s), not the turn cap, not the plugin (off).
  `openrouter.ai` is on Daytona's essential-services list (Daytona network-limits docs), and from the
  host the same model answered an 8,848-token streamed request with tools in 1.5 s minutes later, so
  the likeliest cause is a stalled free upstream; not proven.
- **Run 2, `runs/smoke/free-lightning-circuitbreaker-67/`
  (`nvidia/nemotron-3.5-lightning:free`, thinking low): the chain works end to end.** 15 calls
  answered (bash 8, read 4, edit 3), the 16th stopped by the turn cap (`stopReason: "aborted"`),
  91 s wall, reward 0.0 (unsolved in 15 turns). Cache hit 79% (78,144 of 98,702 prompt tokens).
  The plugin loaded the OpenRouter pool, logged 16 usage records and wrote the receipt.
- **OpenRouter accounting matches Pi's, call by call.** Every successful call's `responseId` is an
  OpenRouter generation id (`gen-...`); `GET /api/v1/generation?id=` found all 15: host `Nvidia`,
  `total_cost` 0, and `native_tokens_prompt` = Pi's `input + cacheRead + cacheWrite`,
  `native_tokens_cached` = Pi's `cacheRead` on all 15. This confirms finding (c) by run on the Chat
  Completions path. The first and last calls carry the same OpenRouter `session_id` (this model sends
  session-affinity headers), so sticky routing is keyed on Pi's session on this path.
- **Pi records OpenRouter's billed cost.** `pi-ai/dist/utils/openrouter-cost.js`
  (`applyOpenRouterReportedCost`, called from `openai-completions.js` and `anthropic-messages.js`)
  replaces `usage.cost.total` with the `cost` OpenRouter reports and sets `totalFromProvider: true`;
  the per-component costs stay at catalog prices. So "prices paid" per call is in Pi's session
  files; the generation lookup adds the serving host (`provider_name`) and `service_tier`.
- **Harbor's trajectory converter drops aborted, empty messages** (`harbor/agents/installed/pi.py`
  1018-1031), so infrastructure failures must be detected from Pi's session files.
