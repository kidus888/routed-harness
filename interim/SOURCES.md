# Sources

For each mechanism the world and its incidents rest on: where it is documented, or where we observed
it in our own runs. Sources are cited by alias; the full references are at the end. "Observed" means
a run in this repository, given by path; "source" means read in the installed code of the pinned
versions (Pi 1.8.0, Harbor 0.28.0).

## Mechanisms by incident

| Incident | Mechanism | Basis | Where |
|---|---|---|---|
| S1 Shared key's rate limit | The plugin's only limit is a per-task cost ceiling inside each Pi session; nothing limits requests across sessions | Source | **Plugin policy** (`cost_ceiling_usd_per_task`), **Plugin policy code** |
| S1 | Several Pi sessions run at once on one OpenRouter key | Source | **Harbor Pi adapter** (one Pi process per trial; `-n` concurrent trials); `scripts/run_config.py` |
| S1 | OpenRouter answers 429 when a key or an upstream provider is over its limit | Documented, observed | **Gateway free-tier limits**; `experiments/NOTES.md` (2026-12-08: two of five free models answered 429 "rate-limited upstream") |
| S2 Sub-task prefix | A cached prefix is reused only when the next prompt starts with exactly the same tokens | Documented | **Prompt caching prices A**, **Prompt caching prices B** |
| S2 | A switch or a different prompt start loses the cache; only staying on the previous model keeps it | Documented, observed | **Pi virtual models** (line 84); **Run: free routed D** (call 6 read 0 cached tokens after the switch) |
| S2 | A sub-task (child session) receives only the spec the parent writes, so its prompt start is whatever the spec template puts first | Source (design) | **Plan**: Task 12, `delegate` tool |
| S3 Failure scored as task | A provider error ends the agent; Harbor still scores the trial reward 0.0 with no exception | Observed | **Run: no credit**, **Run: hung request** |
| S3 | A cancelled request is not retried; Pi retries only transient errors | Documented, observed | **Pi settings** (`retry.*`, `httpIdleTimeoutMs`); **Run: hung request** (`willRetry: false`) |
| S3 | OpenRouter answers small requests on an empty account and bills them minutes later, so a one-token check does not prove a run can finish | Observed | **Run: OpenRouter zero-credit calls** |
| S3 | Harbor's trajectory converter drops aborted, empty messages, so the failure does not show in `trajectory.json` | Source | **Harbor Pi adapter** (lines 1018-1031) |
| S4 Usage fields differ | OpenAI counts cached tokens inside the input count; Anthropic reports cache reads and cache writes in separate fields | Documented | **Prompt caching prices A**, **Prompt caching prices B** |
| S4 | Pi normalises both into `input`, `cacheRead`, `cacheWrite`, and replaces its catalogue total with OpenRouter's billed cost when the reply carries one | Source, observed | **Pi 1.8.0 source** (`openai-completions.js` 1127-1141, `utils/openrouter-cost.js`); **Run: free lightning** (15 of 15 calls match OpenRouter's records) |
| S4 | Harbor sums Pi's per-call totals as `cost_usd` and counts `input + cacheRead + cacheWrite` as prompt tokens | Source | **Harbor Pi adapter** (lines 604-622, 806-836) |
| S4 | OpenRouter serves one model from several hosts, some at other prices (GPT-6 Luna: "flex" at half, "fast" at double) | Documented | **OpenRouter generations** (`provider_name`, `total_cost`); OpenRouter's endpoint list for `openai/gpt-6-luna` |
| S1 | A rate-limited call comes back as HTTP 429 with an `error` object (`code`, `message`); more keys or accounts do not raise the limit | Documented | **OpenRouter errors**; **Gateway free-tier limits** ("Making additional accounts or API keys will not affect your rate limits") |
| S1 | The request log, per-minute counts and the router's per-session budget windows in the evidence | Invented, consistent with the simulation | `world_simulate` of the faulted world: about 40 requests a minute, 30 answered, 10 rejected, from 09:00 |
| S3 | OpenRouter answers 502 when the model's provider is down or sends an invalid answer, 503 when no provider meets the routing rules; Anthropic's own overload error is 529 `overloaded_error` | Documented | **OpenRouter errors**; **Anthropic errors** |
| S3 | The hourly 502 share (about 30% from 02:00) and the failed task's log | Invented, consistent with the simulation | the fault's `share_bp: 3000`; the task log follows Pi's retry behaviour in **Pi settings** |
| S2 | Anthropic reports `cache_read_input_tokens` and `cache_creation_input_tokens`; both 0 means the prompt was not cached; the cache lives 5 minutes by default | Documented | **Prompt caching prices A** |
| S2 | The per-call usage records and the cached share by call type | Invented, priced with the world's documented rates | `kb-providers-and-prices` in `world.yaml` (cache read 0.05x, write 1.25x) |
| S4 | An OpenRouter response carries `usage` with `prompt_tokens`, `completion_tokens`, `prompt_tokens_details.cached_tokens` and `cost` | Documented | **OpenRouter usage accounting** |
| S4 | "API v2" and its rename of `cached_tokens` to `cache_read_tokens` | Invented (in-world), modelled on the real field names; the real Responses API also renames usage fields (`input_tokens`, `input_tokens_details.cached_tokens`) | **OpenRouter usage accounting**; **Prompt caching prices B** |
| World | OpenRouter keeps a session on one host only while sticky routing holds (60 min idle) and fails over to other hosts | Documented | **OpenRouter prompt caching**, **OpenRouter sticky routing** |
| World | Pi sends a session-affinity header for GPT models through OpenRouter, not for Claude | Source | **Pi 1.8.0 source** (`anthropic-messages.js` 910-916; catalogue `compat.sendSessionAffinityHeaders`) |
| World | Floors are applied after the engine's advice; the only fallback (a missing model) goes to the pinned large model | Source | **Plugin policy code**; `plugin/src/router.ts` line 94 |
| World | A switch drops the previous model's thinking blocks | Documented, observed | **Pi virtual models**, **Pi message types**; **Run: free routed D** (`thinkingBlocksDropped: 6`) |
| World | Free-tier request limits on the gateway | Documented | **Gateway free-tier limits** |
| World | Sandboxes reach only listed services on lower tiers; `openrouter.ai` is listed | Documented | **Daytona network limits** |

## Observed runs

All in this repository, run through Harbor 0.28.0 on Daytona with Pi 1.8.0.

- **Run: no credit**: `runs/smoke/pi-haiku-5-5-circuitbreaker-67/` (2026-12-07). Every call returned
  a billing error; reward 0.0, no exception.
- **Run: OpenRouter zero-credit calls**: 2026-12-07, recorded in `experiments/NOTES.md`
  ("A one-token test call is not proof of credit").
- **Run: hung request**: `runs/smoke/free-nemotron-circuitbreaker-67/` (2026-12-07). One request got
  no reply for 181.7 s and was cancelled; reward 0.0, no exception.
- **Run: free lightning**: `runs/smoke/free-lightning-circuitbreaker-67/` (2026-12-07). 15 calls;
  OpenRouter's generation records match Pi's token counts on all 15.
- **Run: free routed D**: `runs/smoke/free-routed-D-sqlmetadata-553/` (2026-12-08). Configuration D on
  a $0 test pool (`config/test-free/`, prices borrowed from the real pool); one switch; reward 1.0.
- **Run: Daytona build hang**: `runs/smoke/free-routed-D-circuitbreaker-67/` (2026-12-08). Sandbox
  creation timed out after 1800 s.
- **Run: Daytona build cancelled**: `runs/smoke/free-routed-D2-circuitbreaker-67/` (2026-12-08).
  `SandboxState.BUILD_FAILED`, "Image processing cancelled", in 1 s.

## References

- **Brier 1950**: Glenn W. Brier, Verification of forecasts expressed in terms of probability, Monthly
  Weather Review 78(1):1–3, 1950. https://doi.org/10.1175/1520-0493(1950)078%3C0001:VOFEIT%3E2.0.CO;2
  (full text not opened).
- **Daytona network limits**: Daytona, Network limits (firewall), documentation.
  https://www.daytona.io/docs/en/network-limits (opened 2026-12-07).
- **Gateway free-tier limits**: OpenRouter, API limits. https://openrouter.ai/docs/api-reference/limits
- **Anthropic errors**: Anthropic, Claude API errors, documentation.
  https://platform.claude.com/docs/en/api/errors (opened 2026-12-09).
- **Harbor Pi adapter**: Harbor 0.28.0 (PyPI `harbor==0.28.0`), `harbor/agents/installed/pi.py`
  (read 2026-12-07).
- **OpenRouter generations**: OpenRouter, Get request and usage metadata for a generation, API
  reference. https://openrouter.ai/docs/api-reference/get-a-generation (opened 2026-12-07).
- **OpenRouter errors**: OpenRouter, Errors and debugging, API reference.
  https://openrouter.ai/docs/api-reference/errors (opened 2026-12-09).
- **OpenRouter prompt caching**: OpenRouter, Prompt caching, documentation.
  https://openrouter.ai/docs/guides/features/prompt-caching (opened 2026-12-07).
- **OpenRouter sticky routing**: OpenRouter, The cheapest token is a cached one: prompt caching and
  sticky routing, blog. https://openrouter.ai/blog/tutorials/prompt-caching-sticky-routing/
  (opened 2026-12-07).
- **OpenRouter usage accounting**: OpenRouter, Usage accounting, documentation.
  https://openrouter.ai/docs/use-cases/usage-accounting (opened 2026-12-09).
- **Pi 1.8.0 source**: `@earendil-works/pi-ai@1.8.0` (npm), files `dist/api/anthropic-messages.js`,
  `dist/api/openai-completions.js`, `dist/utils/openrouter-cost.js`, `dist/providers/data/openrouter.json`
  (read 2026-12-07).
- **Pi extensions**: Pi, Extension API. https://docs.pi.dev/latest/extensions
- **Pi message types**: `@earendil-works/pi-coding-agent@1.8.0`, `docs/message-types.md`.
- **Pi settings**: `@earendil-works/pi-coding-agent@1.8.0`, `docs/settings.md`.
- **Pi virtual models**: `@earendil-works/pi-coding-agent@1.8.0`, `docs/virtual-models.md`.
- **Plan**: this repository, `docs/superpowers/plans/2026-12-06-routed-harness.md`.
- **Plugin policy**: this repository, `policy/policy.yaml` (version 1.1.0).
- **Plugin policy code**: this repository, `plugin/src/policy.ts`.
- **Plugin rules engine**: this repository, `plugin/src/engines/rules.ts`.
- **Prompt caching prices A**: Anthropic, Prompt caching, Claude developer documentation.
  https://platform.claude.com/en/docs/build-with-claude/prompt-caching
- **Prompt caching prices B**: OpenAI, Prompt caching, API documentation.
  https://developers.openai.com/api/docs/guides/prompt-caching.md
