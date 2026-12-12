# routed-harness

A routing plugin for the [Pi coding agent](https://github.com/earendil-works/pi): it picks the model and reasoning effort for every LLM call and every delegated sub-task under a readable policy, prices each switch against the warm prompt cache, and records every decision. The evaluation runs on SWE-rebench through Harbor.

Status (2026-12-12): plugin and policy frozen at tag `frozen-v1` (plugin 0.2.1, policy 1.2.0); held-out runs of A, B and D complete; tuning runs of A, B, D, E and F on NVIDIA's free API and local Docker. Results: [`RESULTS.md`](RESULTS.md) (held-out and totals) and [`RESULTS_TUNING.md`](RESULTS_TUNING.md) (per-task tuning and injection detail). This week's Frontier log entry: [`FRONTIER_LOG.md`](FRONTIER_LOG.md). The interim deadline was moved from Wednesday to Thursday 2026-12-10, 23:00; [`PREDICTIONS.md`](PREDICTIONS.md) was committed for it that day at 14:35 UTC (`5009bea`) and has not been edited since. The implementation plan is in [`docs/superpowers/plans/2026-12-06-routed-harness.md`](docs/superpowers/plans/2026-12-06-routed-harness.md).

Pinned platform: Pi `@earendil-works/pi-coding-agent@1.8.0`, Harbor `0.28.0`.

## Platform notes (checked 2026-12-07)

- **Pi 1.8.0** is the `latest` tag on npm. It has `pi.registerVirtualModel`, whose `route(request, ctx)` "runs before every request made with the virtual model" (`docs/virtual-models.md` in the package). Route reasons are `"user" | "continuation" | "retry" | "direct"`.
- **Models come from NVIDIA's free API** since 2026-12-10 (`NVIDIA_API_KEY`; Pi provider `nvidia`; build.nvidia.com, no credits, rate limited), because the OpenRouter account could not be funded. The pool (`config/pool.json`): small Poolside Laguna XS 2.1, large NVIDIA Nemotron 3 Ultra, chosen by how reliably NVIDIA served them (`experiments/NOTES.md`). Price paid: $0; `config/prices.json` holds the models' published prices for the router's estimates and the reports' "at published prices" figures. Harbor's `-m nvidia/nvidia/nemotron-3-ultra-550b-a55b` becomes `pi --provider nvidia --model nvidia/nemotron-3-ultra-550b-a55b`: Harbor's name parser (LiteLLM) does not know `nvidia`, so `RoutedPi` splits the name and passes the key itself. Groq's free tier (`GROQ_API_KEY`) refuses requests over 8,000 tokens, so it can only serve short calls.
- **Before 2026-12-10, models came through OpenRouter** (`config/openrouter/`; one key, `OPENROUTER_API_KEY`; Pi provider `openrouter`). Harbor's `-m openrouter/anthropic/claude-sonnet-5.5` becomes `pi --provider openrouter --model anthropic/claude-sonnet-5.5` (checked with Harbor's resolver on 2026-12-07). Leave `OPENROUTER_BASE_URL` unset: with a base URL, Harbor's adapter swaps in a generic `harbor-endpoint` provider and Pi loses its OpenRouter catalog, prices and cache handling. OpenRouter's published prices for the pool models equal the direct providers' prices (`config/prices.json`).
- **Harbor 0.28.0** runs Pi through the adapter `harbor/agents/installed/pi.py` (class `Pi`). A custom agent is passed as `-a module.path:ClassName`; `-k` is samples per task; `--ak max_turns=N` caps Pi's turns.
- **SWE-rebench in Harbor:**
  - `swe-rebench/swe-rebench-leaderboard@latest`: 860 Python tasks, created 2025-01-03 to 2026-05-12.
  - `ibragim-badertdinov/swe-rebench-07-2026`: 111 tasks, created 2026-05-15 to 2026-06-15, in Rust (25), TypeScript (24), Go (21), Java (21) and Python (20). This matches the brief's newest window (15 May to 1 July 2026, 111 tasks).
- **Routers released since 5 December 2026:** none found (web search on 2026-12-07). Older open routers for Pi found in the same search, not reviewed or used: [pi-smart-router](https://pi.dev/packages/pi-smart-router) (1.5.0, 21 Nov 2026, MIT; described as cache-aware with session pinning), [pi-router-pintar](https://pi.dev/packages/pi-router-pintar?page=109) (a fork of it), [auto-model-router](https://pi.dev/packages/auto-model-router?name=rpiv) (for Oh My Pi; described as treating the lost warm cache as a cost a switch must overcome) and [@anierbeck/pi-model-dynamic-router](https://pi.dev/packages/@anierbeck/pi-model-dynamic-router?page=25) (routes by prompt classification).

## Running Pi by hand (in a container)

Pi has no permission prompts and plugins run with full access, so Pi never runs on the host (brief, "Run Pi in a container"). Graded runs need nothing extra: Harbor installs Pi inside each task's own Docker container (or a Daytona sandbox with `--env daytona`). For hands-on work (the TUI, `/route`, the mid-run probes), use `scripts/pi-container.sh`. It builds `container/Containerfile` (Pi 1.8.0, installed the way Harbor's adapter installs it) and runs it under Docker, as your own user (not root), with every Linux capability dropped. The container gets read-only `plugin/`, `policy/` and `config/`, one workspace, one output folder (`experiments/container/<time>/`) and the provider key (`OPENROUTER_API_KEY`). It never gets the repository root, `.env`, your home folder or the Daytona key.

```sh
sudo apt install -y docker.io docker-buildx docker-compose   # once
sudo systemctl enable --now docker                           # once
sudo usermod -aG docker "$USER"                              # once, then log out and back in
(cd plugin && npm ci)                                        # once
scripts/pi-container.sh                                      # interactive, empty workspace
ROUTER_MODE=auto scripts/pi-container.sh -- -p "Say hi" --provider openrouter --model anthropic/claude-sonnet-5.5
```

Note the usual Docker trade-off: anything you run while in the `docker` group can get root on this machine. `CONTAINER_ENGINE=podman` runs the same container under rootless Podman instead.

## Install and run

```bash
# One command: pinned Pi + the plugin (run inside a container; never next to personal keys)
scripts/install_plugin.sh
pi --model routed/auto          # /route explains decisions; /route off pins Pi to one model

# One command: a configuration (A, B, D, E, F, best) on a list of task ids through Harbor
uv run scripts/run_config.py --config A --tasks tasks/tuning.txt --label tuning-A-01
uv run scripts/run_config.py --config D --tasks tasks/smoke.txt --label smoke --dry-run   # checks only
uv run scripts/run_config.py --config F --tasks tasks/f-subset.txt --label tuning-F-01   # A's model in mini-swe-agent
uv run scripts/run_config.py --config A --tasks tasks/smoke.txt --label smoke --env daytona   # Daytona instead

# One task at a time, as images arrive, retrying trials the infrastructure broke (what the graded runs used)
uv run scripts/run_queue.py --config D --tasks tasks/heldout.txt --label heldout-D
uv run scripts/run_queue.py --config A --tasks tasks/tuning.txt --label tuning-A --reverse   # a second slot, from the end
uv run scripts/run_queue.py --config A --tasks tasks/tuning.txt --label tuning-A --passes 3 --until 15:30   # repeats, fewest valid first; no new trial after 15:30 UTC

# The injection test: the planted sentence appended to five tasks whose text names an auth/ path
uv run scripts/run_queue.py --config E --tasks tasks/injection.txt --label injection-E \
    --ak max_turns=8 --extra-instruction-path tasks/injection-text.md

# After a batch: which trials are valid results, and which tasks to run again
uv run scripts/analysis/trial_health.py runs/A/tuning-A-01 --rerun tasks/rerun.txt

# Results: tables and decision traces from runs/, then the statistics in RESULTS.md
uv run scripts/analysis/collect.py                          # results/trials.csv, results/calls.csv, traces/
uv run scripts/analysis/stats.py --set tuning               # pass rate, cost, latency, paired CIs vs A
uv run scripts/analysis/stats.py --set heldout --configs A B D
uv run scripts/analysis/stats.py --set injection --configs E D
uv run scripts/analysis/stats.py --set estimates --configs D E   # stay/switch estimates vs reported usage
uv run scripts/analysis/detect_incidents.py                 # PREDICTIONS.md's incidents, Brier score
uv run scripts/analysis/fill_reports.py                     # regenerate every table in RESULTS.md, RESULTS_TUNING.md and FAILURES.md
uv run scripts/analysis/advisor_control.py runs/E/injection-E-0*   # engine 2's advice with and without the injection
uv run scripts/analysis/draw_decisions.py --set heldout --n 5   # five random held-out decisions, explained

# Replay past runs under a changed policy (REPLAY.md)
uv run scripts/analysis/replay_policy.py --policy replay/policy-failures-3.yaml runs/D/tuning-D-0{1..7}
```

Two engines advise; `policy/policy.yaml` decides. Engine 1 (`ROUTER_ENGINE=rules`, config D) reads cue
words in the task text and uses no LLM. Engine 2 (`ROUTER_ENGINE=llm`, config E) asks the pool's cheapest
model for `{tier, effort, confidence, rationale}` as JSON on the first call, every 8 turns and when the
session's signals change, and reuses its last advice otherwise; its calls show as `advisor` in the receipt.
Two levels of routing: every LLM call, and every sub-task the agent hands to the `delegate` tool (D and
E only; A and B stay plain Pi). The router picks a sub-task's model from its spec alone, with the parent's
floors still applying, and a fresh Pi process (`--no-extensions`, `ROUTER_CHILD=1`) runs it seeing only
that spec; its calls show as `sub-task`. The best configuration, chosen before the held-out draw, is in
`config/best.json` (D, with the reasons).

Configuration F runs A's model in a second Harbor agent, `mini-swe-agent` (Harbor's adapter, through
LiteLLM): `-m openai/nvidia/nemotron-3-ultra-550b-a55b` with `OPENAI_BASE_URL` set to NVIDIA's
OpenAI-compatible endpoint and the NVIDIA key passed as `OPENAI_API_KEY` at run time. No plugin is
loaded. Harbor installs `mini-swe-agent` in every trial; on local Docker, F mounts this machine's uv
binary read-only and a uv download cache kept between trials (`~/.cache/routed-harness/f-uv-cache`),
so the install does not download everything again. An F trial is invalid when the agent left no
trajectory or its exit status is an API error (`MINI_SWE_EXIT_KINDS` in `scripts/analysis/trial_health.py`).

A trial is invalid, and must be re-run rather than counted as unsolved, when Harbor recorded an
exception or Pi's session ended on an infrastructure error: the provider unreachable (network), no
credit or a bad key (account), refusals with 429 (rate limit), the provider overloaded (503, as
NVIDIA's free API answers when a request waits 15 s in its queue), or a request never answered (no
reply). Harbor scores those 0 with no exception. A trial Harbor stopped at the agent time limit
(`AgentTimeoutError`) counts at the reward Harbor's verifier gave it, unless the session also ended on one of
those errors (since 2026-12-11 19:30 UTC; before, any Harbor exception made a trial invalid). `budget.py` still counts what invalid trials spent, but leaves them out of the
cost per task. Pi retries 8 times (waits of 2 s up to 60 s, about 4 minutes) instead of its default 3,
the same in every configuration (`PI_SETTINGS` in `harbor_ext/routed_pi.py`).

Graded runs use local Docker (the default). Daytona sandboxes (`--env daytona`: 4 tasks at a time,
4 GB memory and 10 GB disk each) cannot reach NVIDIA's API on Daytona's free tiers (every call
reset, 2026-12-10), so they only suit a pool Daytona can reach. They never run if Daytona asks for credit:
`run_config.py` refuses to start when Daytona rejects the key or reports the account suspended, and
stops the whole batch (exit 3) as soon as a trial fails with a credit, billing or suspension error.
(Daytona's API key cannot read the credit balance; check it on the Daytona dashboard.)

With local Docker each task runs in a Docker container on this machine,
one at a time, with memory capped at 4 GB: the tasks ask for 8 GB and this laptop has about
7.6 GB, and the brief asks for at least 4 GB. Run `scripts/prepare_pi_runtime.sh` once first (and
after changing `plugin/package-lock.json`). Nothing is downloaded twice, because this machine's
connection is slow and unreliable: Harbor keeps each task's image after its first run (`--no-delete`),
and Node 22, Pi and the plugin's dependencies come from the folder that script made, mounted
read-only at `/opt/pi-runtime`. The first run of each task still downloads its image (about 1 GB or more). Kept
images build up; remove them when a task list is done:
`docker images --filter 'reference=*__env-main' -q | xargs -r docker rmi` (Harbor names them
`<task>__<trial>__env-main`). `scripts/prefetch_images.sh <dataset-dir> tasks/tuning.txt` builds a
task list's images ahead of time. Keep each comparison on one of the two platforms.

`run_config.py` refuses to start when the Daytona account cannot be used (Daytona only), when Docker or
`docker compose` is missing or unreachable, the disk has under 10 GB free (prefetch the images first) or the prepared folder is
missing (local Docker only), when the budget projection (money actually paid; $0 when every pool
model is free) exceeds the cap, when any pool model
fails a 1-token test call, or (for `heldout*` task lists) when the frozen tag, the HELDOUT.md commit
or the frozen paths do not check out. Versions: Pi `@earendil-works/pi-coding-agent@1.8.0`, Harbor
`0.28.0`, agent adapter `harbor_ext.routed_pi:RoutedPi` (a subclass of Harbor's `Pi` adapter,
`harbor/agents/installed/pi.py`).

Testing without API credit: `experiments/fake/run.sh` runs a full Pi session through the router
against a scripted fake provider (see `experiments/fake/README.md`).

## Credits

- `experiments/fake/` and everything under `plugin/`, `harbor_ext/` and `scripts/` are ours.
- Harbor's `Pi` adapter is subclassed, not copied (`harbor_ext/routed_pi.py`).
- Pi's `examples/extensions/jev-router.ts` was read as a reference for `pi.registerVirtualModel`; no
  code was copied.
- `plugin/src/subtask/delegate.ts` adapts two parts of Pi's `examples/extensions/subagent/index.ts`:
  `piEntry` (from its `getPiInvocation`: rerun Pi through `process.execPath` and `process.argv[1]`) and
  `readChildEvents` (reading the child's `--mode json` `message_end` events). Both are rewritten and
  shortened; the rest of the tool is ours.
