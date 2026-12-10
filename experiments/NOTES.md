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

## Free routing test: configuration D on a $0 test pool (2026-12-08)

Setup: `ROUTER_MODE=auto ROUTER_ENGINE=rules`, `ROUTER_POOL=config/test-free/pool.json`,
`ROUTER_PRICES=config/test-free/prices.json` (small = `nvidia/nemotron-3.5-lightning:free`, large =
`nvidia/nemotron-3-ultra-550b-a55b:free`; prices borrowed from the real pool, so dollar figures are
fictional), `-m` the large model, `--ak max_turns=25`, Daytona.

- **Daytona can wedge a task's image.** `runs/smoke/free-routed-D-circuitbreaker-67/`: sandbox
  creation hung until Harbor's 1800 s limit (`EnvironmentStartTimeoutError`; no leftover sandboxes on
  the account). The retry (`free-routed-D2-circuitbreaker-67/`) failed in 1 s with
  `SandboxState.BUILD_FAILED`, "Image processing cancelled": Daytona caches the Dockerfile build and
  kept the cancelled one. `--force-build` does not change Harbor's Dockerfile path
  (`Image.from_dockerfile`), and the build is not listed among the account's snapshots. Harbor
  records these as exceptions, not reward 0. `--environment-build-timeout-multiplier 0.25` makes a
  hang fail in 450 s (a normal start took 48 s).
- **Routing works end to end** (`runs/smoke/free-routed-D-sqlmetadata-553/`, reward 1.0, 3 min 35 s):
  26 decisions and 26 usage records; started on small (engine advice, reason `user`); one switch at
  call 6 (`step_up.no_progress`, effort medium -> high); the first call on the large model read 0
  cached tokens, as the estimate assumed, and cache reads resumed from the next call. The plugin
  logged `thinkingBlocksDropped: 6` at the switch (scenario 3's mechanism, observed). OpenRouter
  served both models from Nvidia under one `session_id`, so the session id survives a model switch.
  Decision time at most 1 ms per call.
- **Policy finding 1: exploration counts as "no progress".** The agent made no edit until call 20
  (it was locating and reading code), so `turns_without_progress: 6` fired at call 6 while it was
  still exploring. Most tasks begin with 6 or more turns of reading, so this rule will move most
  tasks to the large tier early.
- **Policy finding 2: step-down depends on visible tests.** The agent never ran the test suite (it
  checked its fix with `python3 -c` scripts), so `testsNowPassing` stayed false and
  `step_down.require_tests_passing` could never fire; the task stayed on the large tier to the end.
  The receipt shows the routed run costing more than the pinned estimate ($0.188 vs $0.136 at the
  borrowed prices).
- **Cache reads come in blocks on this host.** Reported `cacheRead` values are multiples of fixed
  blocks (2112, 4224, 4384, 13152, 17536, 21920), not the whole prefix, and call 9 read 0 on the same
  model and host (prompt 15,697). The plugin's warm-prefix estimate overstates cache reads here.
  Free Nvidia host only; to check on the real pool.
- **The agent does not start in the repository.** Pi's session `cwd` was `/root` (sql-metadata) and
  `/` (circuitbreaker); the code is in `/testbed`, and neither `instruction.md` nor `task.toml`
  (`[environment] workdir` unset) says so. Every configuration pays for the search (5 calls here).
- **OpenRouter returns 429 for upstream limits.** 2026-12-08, one tool-calling request to each of five
  free models: `google/gemma-4-31b-it:free` and `particle-ai/particle-1:free` answered HTTP 429
  "temporarily rate-limited upstream" (the first also on 2026-12-07); the three Nvidia-hosted models
  answered. Evidence for interim incident S1 (rate limits on a shared key).

## Local Docker instead of Daytona (2026-12-10)

Decision (user, 2026-12-10): run every container in Docker on this laptop (4 CPUs, 7.6 GB RAM,
61 GB free disk, Wi-Fi); Daytona stays available as `run_config.py --env daytona`. Same free test
as 2026-12-08 (configuration D, `config/test-free/`, `sql-metadata-553`, `max_turns=25`).

- **Run 1** (`runs/smoke/free-routed-D-docker-sqlmetadata-553/`): building the task's container took
  10 min 19 s (image download), then installing nvm, Node 22 and Pi in it hit Harbor's 6-minute agent
  setup limit (`AgentSetupTimeoutError`). Pi never started.
- **Run 2** (`free-routed-D-docker2-...`, setup limit x3): container ready in 18 s (image still
  present), then the install ran 8 min 23 s and failed when GitHub reset the connection while
  cloning nvm (`NonZeroAgentExitCodeError`). Pi never started.
- **Cause: this connection, not Docker.** On the host itself, three 30 s downloads of nvm's 346 KB
  archive from GitHub reached 0.5 to 4.9 KB/s; in a container the same file took 80 s, timed out, then
  took 4 s. Node's 30 MB tarball: 0.18 MB/s on the host, 8 MB/s in a container a minute later.
- **Harbor deletes each task's image after a run** (`docker compose down --rmi local`), so every run
  of a task downloads it again; `--no-delete` keeps it (`docker compose down` without `--rmi`).
- **Change:** `run_config.py --env docker` (the default) passes `--no-delete`, a 3x setup limit and
  `--mounts` for a folder made once by `scripts/prepare_pi_runtime.sh` (Node 22, Pi 1.8.0 and the
  plugin's dependencies); `RoutedPi.install()` uses that folder when it is mounted and downloads as
  Harbor does when it is not (Daytona). The only per-task download left is each task's image, once.
- **Run 3** (`free-routed-D-docker3-...`, prepared folder mounted): container ready in 13 s, agent
  setup 4 s (was over 6 min), Pi ran 218 s, tests 3 s; the task image is now kept (3.25 GB, named
  `<task>__<trial>__env-main`). (A first try failed at once: Harbor's `--mounts` takes Compose's long
  form, `{"type": "bind", "source", "target", "read_only"}`, not `src:dst:ro`; a test now runs the
  mount through Harbor's own `EnvironmentConfig`.)
- **Run 3 scored 0 because of the network, not the model:** 11 calls (26 on Daytona); 14 requests
  failed with `Connect Timeout Error (openrouter.ai:443, timeout: 10000ms)` and 4 with
  `read ECONNRESET`; Pi's automatic retry (3 attempts, 2/4/8 s) gave up and the session ended.
  Harbor recorded reward 0 with no exception, so a pass rate computed from such runs would count
  network failures as unsolved tasks.
- **Safeguards (2026-12-10).** (1) Pi's settings now allow 8 automatic retries (2, 4, 8, 16, 32,
  60, 60, 60 s) instead of 3, in every configuration (`PI_SETTINGS`); runs before this used 3.
  (2) `scripts/analysis/trial_health.py` marks a trial invalid when Harbor recorded an exception or
  Pi's session ended on a network, account (credit or key) or no-reply error, and lists the tasks to
  re-run; `budget.py` leaves invalid trials out of cost per task. On `runs/smoke/` it finds 3 valid
  and 10 invalid trials: besides the five Harbor exceptions, four "reward 0" runs from 2026-12-07
  (Sonnet, Haiku, GPT, routed-nocredit) were refused for credit on their first call, and the
  free-nemotron run got no reply. None of those five was a task the agent failed.
- **Run 4** (`free-routed-D-docker4-...`, 8 retries): solved (reward 1, both tests pass), valid.
  Container 6 s, agent setup 2 s, Pi 213 s, tests 4 s. 26 calls (6 small, 20 large), one switch,
  cache hit 83%; at the borrowed prices routed $0.168 vs pinned estimate $0.126, the same pattern
  as the Daytona run (policy findings 1 and 2 above). No retry was needed in this run, so the 8-retry
  setting is not yet tested against a real outage.
- **Decision (user, 2026-12-10): run the work on Daytona for now.** `run_config.py` defaults to
  `--env daytona` again; `--env docker` keeps everything above. Pi's 8 retries and the trial checker
  apply to both.
- **Daytona check of the updated agent** (`free-routed-D-daytona2-...`, 2026-12-10): with no prepared
  folder, `RoutedPi` downloaded nvm, Node and Pi as Harbor does (agent setup 28 s) and the plugin
  setup fell back to `npm ci`; Pi ran with `maxAttempts: 8`. The run then hit OpenRouter's
  **free-models-per-day** limit (HTTP 429, "Add 10 credits to unlock 1000 free model requests per
  day"); Pi retried twice and its last event said only "Retry cancelled", so the first version of
  `trial_health.py` called the run valid. Fixed: a "rate limit" kind, and when retries end without
  a recognisable error the checker uses the error Pi was retrying. On `runs/smoke/`: 4 valid,
  11 invalid. Free-model tests are blocked until the daily limit resets, or 10 USD of credit is added.
- **Decision (user, 2026-12-10, later): graded runs on local Docker.** `run_config.py` defaults to
  `--env docker` again. Estimate from runs 1 and 4: about 10 min per first image download (much more
  when the connection is slow), about 4 min per run once the image is kept, one run at a time.

## Models without OpenRouter credit: Groq and NVIDIA free APIs (2026-12-10)

The user cannot add OpenRouter credit. Without credit OpenRouter refuses paid models and allows 50
free-model requests a day; the graded runs need roughly 3,000-7,000 calls. The brief allows free
tiers ("Use any providers and models you can reach, free tiers included").

- **Groq (free key): unusable for the agent.** Its limits header says 1,000 requests a day but
  8,000 tokens a minute, and it refuses any single request above that: HTTP 413 "Request too large
  ... tokens per minute (TPM): Limit 8000, Requested 13602". In the solved Docker run (docker4),
  19 of 26 Pi calls had prompts over 8,000 tokens (median about 15,500). Kept for short calls only
  (engine 2's advice).
- **NVIDIA (build.nvidia.com, free key): works.** No credits since 2025; rate limited (third-party
  reports: about 40 requests a minute). Pi 1.8.0 ships an `nvidia` provider with 11 models; Harbor's
  name parser (LiteLLM) calls the provider `nvidia_nim` and returns none for `nvidia/...`, so
  `RoutedPi` splits the name itself and passes `NVIDIA_API_KEY` (KEY_NAMES).
- **Reliability decides the pool.** Six task-sized (about 15k-token) tool-calling requests per
  model, one at a time: Nemotron 3 Ultra 6/6 (3.2-8.5 s), Nemotron 3.5 Lightning 6/6 (2.5-5.1 s,
  but only 2 tool calls), Poolside Laguna XS 2.1 6/6 (1.6-3.3 s), StepFun Step 5 preview 6/6
  (7.9-55 s), Mistral Large 4 5/6 (3.7-74 s, one no-reply in 120 s), Kimi K3.1 Pro 2/6 (four
  `503 Overloaded: queue max_wait_ms limit reached (15000)`). GLM 5.3 Flash did not answer in
  180 s and MiniMax M3.1 Flash took 175 s, on one request each.
- **Test run with Kimi K3.1 Pro as large** (`runs/smoke/nvidia-routed-D-sqlmetadata-553/`,
  configuration D, local Docker, no turn cap): reward 0 after 15 min, but 19 of Kimi's 28 calls
  were 503 Overloaded (plus one 429), and Pi's session ended when 8 retries in a row failed. The
  trial checker called it valid; it now has an `overloaded` kind (503/502/504/529, "Overloaded",
  "max_wait_ms") and marks it invalid.
- **Pool** (drafted in `config/nvidia/`, now `config/pool.json`; the OpenRouter pool moved to `config/openrouter/`): small Poolside Laguna XS 2.1, large NVIDIA Nemotron 3 Ultra:
  two makers, both reliable. Published prices: Laguna $0.06 / $0.12 per 1M tokens (unofficial:
  third-party listings; not on OpenRouter's list or poolside.ai on 2026-12-10), Ultra $0.30 / $1.20
  (OpenRouter): 5x on input and 10x on output, above the brief's 3x. Price paid: $0.
- **Prompt caching is mostly absent:** NVIDIA reported 0 cached tokens on fresh 13.6k-token
  requests, and 9.6% cache-read tokens over the Kimi test run.

## Daytona cannot reach NVIDIA's API (2026-12-10, 16:10-16:40 UTC)

`runs/smoke/daytona-blocked-A-tuning/` (configuration A, tuning set, Daytona, 4 at a time; first named runs/A/tuning-A-1): the first 6 trials made
no successful model call; every request to `integrate.api.nvidia.com` ended in `Connection error.:
read ECONNRESET` (9 per trial, Pi's retries). The same pool worked from local Docker an hour earlier
(`runs/smoke/nvidia2-routed-D-sqlmetadata-553/`, solved). Daytona's documentation: Tier 1 and 2
organizations get restricted network access (essential services such as package registries only),
and sandbox settings cannot override it; full access comes with Tier 3. Pi's own install (GitHub,
npm) worked in the same sandboxes, and openrouter.ai worked from Daytona on 2026-12-08. The batch was
stopped (SIGINT to Harbor; no sandboxes left on the account). All 6 trials are invalid (network).
Decision rule from the user: no graded runs if Daytona asks for credit, so Daytona is out for an
NVIDIA pool.
