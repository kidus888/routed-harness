# routed-harness

A routing plugin for the [Pi coding agent](https://github.com/earendil-works/pi): it picks the model and reasoning effort for every LLM call and every delegated sub-task under a readable policy, prices each switch against the warm prompt cache, and records every decision. The evaluation runs on SWE-rebench through Harbor.

Status: planning. The implementation plan is in [`docs/superpowers/plans/2026-12-06-routed-harness.md`](docs/superpowers/plans/2026-12-06-routed-harness.md).

Pinned platform: Pi `@earendil-works/pi-coding-agent@1.8.0`, Harbor `0.28.0`.

## Platform notes (checked 2026-12-07)

- **Pi 1.8.0** is the `latest` tag on npm. It has `pi.registerVirtualModel`, whose `route(request, ctx)` "runs before every request made with the virtual model" (`docs/virtual-models.md` in the package). Route reasons are `"user" | "continuation" | "retry" | "direct"`.
- **Harbor 0.28.0** runs Pi through the adapter `harbor/agents/installed/pi.py` (class `Pi`). A custom agent is passed as `-a module.path:ClassName`; `-k` is samples per task; `--ak max_turns=N` caps Pi's turns.
- **SWE-rebench in Harbor:**
  - `swe-rebench/swe-rebench-leaderboard@latest`: 860 Python tasks, created 2025-01-03 to 2026-05-12.
  - `ibragim-badertdinov/swe-rebench-07-2026`: 111 tasks, created 2026-05-15 to 2026-06-15, in Rust (25), TypeScript (24), Go (21), Java (21) and Python (20). This matches the brief's newest window (15 May to 1 July 2026, 111 tasks).
- **Routers released since 5 December 2026:** none found (web search on 2026-12-07). Older open routers for Pi found in the same search, not yet reviewed: [pi-smart-router](https://pi.dev/packages/pi-smart-router) (1.5.0, 21 Nov 2026, MIT; described as cache-aware with session pinning), [pi-router-pintar](https://pi.dev/packages/pi-router-pintar?page=109) (a fork of it), [auto-model-router](https://pi.dev/packages/auto-model-router?name=rpiv) (for Oh My Pi; described as treating the lost warm cache as a cost a switch must overcome) and [@anierbeck/pi-model-dynamic-router](https://pi.dev/packages/@anierbeck/pi-model-dynamic-router?page=25) (routes by prompt classification).
