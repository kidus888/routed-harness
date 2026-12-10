# routed-harness

A routing plugin for the [Pi coding agent](https://github.com/earendil-works/pi): it picks the model and reasoning effort for every LLM call and every delegated sub-task under a readable policy, prices each switch against the warm prompt cache, and records every decision. The evaluation runs on SWE-rebench through Harbor.

Status: plugin, Harbor agent and run command built and tested (no graded runs yet: API credit pending). The implementation plan is in [`docs/superpowers/plans/2026-12-06-routed-harness.md`](docs/superpowers/plans/2026-12-06-routed-harness.md).

Pinned platform: Pi `@earendil-works/pi-coding-agent@1.8.0`, Harbor `0.28.0`.

## Platform notes (checked 2026-12-07)

- **Pi 1.8.0** is the `latest` tag on npm. It has `pi.registerVirtualModel`, whose `route(request, ctx)` "runs before every request made with the virtual model" (`docs/virtual-models.md` in the package). Route reasons are `"user" | "continuation" | "retry" | "direct"`.
- **Models come through OpenRouter** (one key, `OPENROUTER_API_KEY`; Pi provider `openrouter`). Harbor's `-m openrouter/anthropic/claude-sonnet-5.5` becomes `pi --provider openrouter --model anthropic/claude-sonnet-5.5` (checked with Harbor's resolver on 2026-12-07). Leave `OPENROUTER_BASE_URL` unset: with a base URL, Harbor's adapter swaps in a generic `harbor-endpoint` provider and Pi loses its OpenRouter catalog, prices and cache handling. OpenRouter's published prices for the pool models equal the direct providers' prices (`config/prices.json`).
- **Harbor 0.28.0** runs Pi through the adapter `harbor/agents/installed/pi.py` (class `Pi`). A custom agent is passed as `-a module.path:ClassName`; `-k` is samples per task; `--ak max_turns=N` caps Pi's turns.
- **SWE-rebench in Harbor:**
  - `swe-rebench/swe-rebench-leaderboard@latest`: 860 Python tasks, created 2025-01-03 to 2026-05-12.
  - `ibragim-badertdinov/swe-rebench-07-2026`: 111 tasks, created 2026-05-15 to 2026-06-15, in Rust (25), TypeScript (24), Go (21), Java (21) and Python (20). This matches the brief's newest window (15 May to 1 July 2026, 111 tasks).
- **Routers released since 5 December 2026:** none found (web search on 2026-12-07). Older open routers for Pi found in the same search, not yet reviewed: [pi-smart-router](https://pi.dev/packages/pi-smart-router) (1.5.0, 21 Nov 2026, MIT; described as cache-aware with session pinning), [pi-router-pintar](https://pi.dev/packages/pi-router-pintar?page=109) (a fork of it), [auto-model-router](https://pi.dev/packages/auto-model-router?name=rpiv) (for Oh My Pi; described as treating the lost warm cache as a cost a switch must overcome) and [@anierbeck/pi-model-dynamic-router](https://pi.dev/packages/@anierbeck/pi-model-dynamic-router?page=25) (routes by prompt classification).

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

# One command: a configuration (A, B, D, E, best) on a list of task ids through Harbor
uv run scripts/run_config.py --config A --tasks tasks/tuning.txt --label tuning-1
uv run scripts/run_config.py --config D --tasks tasks/smoke.txt --label smoke --dry-run   # checks only
uv run scripts/run_config.py --config A --tasks tasks/smoke.txt --label smoke --env daytona   # Daytona instead

# After a batch: which trials are valid results, and which tasks to run again
uv run scripts/analysis/trial_health.py runs/A/tuning-1 --rerun tasks/rerun.txt
```

A trial is invalid, and must be re-run rather than counted as unsolved, when Harbor recorded an
exception or Pi's session ended on an infrastructure error: the provider unreachable (network), no
credit or a bad key (account), refusals with 429 (rate limit), or a request never answered (no
reply). Harbor scores those 0 with no exception. `budget.py` still counts what invalid trials spent, but leaves them out of the
cost per task. Pi retries 8 times (waits of 2 s up to 60 s, about 4 minutes) instead of its default 3,
the same in every configuration (`PI_SETTINGS` in `harbor_ext/routed_pi.py`).

Graded runs use local Docker: each task runs in a Docker container on this machine (`-e docker`),
one at a time, with memory capped at 4 GB: the tasks ask for 8 GB and this laptop has about
7.6 GB, and the brief asks for at least 4 GB. Run `scripts/prepare_pi_runtime.sh` once first (and
after changing `plugin/package-lock.json`). Nothing is downloaded twice, because this machine's
connection is slow and unreliable: Harbor keeps each task's image after its first run (`--no-delete`),
and Node 22, Pi and the plugin's dependencies come from the folder that script made, mounted
read-only at `/opt/pi-runtime`. The first run of each task still downloads its image (about 1 GB or more). Kept
images build up; remove them when a task list is done:
`docker images --filter 'reference=*__env-main' -q | xargs -r docker rmi` (Harbor names them
`<task>__<trial>__env-main`). `--env daytona` runs tasks in Daytona sandboxes instead (4 at a time,
10 GB disk each, downloads in the cloud); keep each comparison on one of the two.

`run_config.py` refuses to start when Docker or `docker compose` is missing or unreachable, the disk
has under 30 GB free or the prepared folder is missing (local Docker only), when the budget projection
exceeds the cap, when any pool model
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
  code was copied. The sub-task tool (still to come) will adapt Pi's `examples/extensions/subagent`;
  the adapted lines will be marked here.
