# routed-harness

A routing plugin for the [Pi coding agent](https://github.com/earendil-works/pi): it picks the model and reasoning effort for every LLM call and every delegated sub-task under a readable policy, prices each switch against the warm prompt cache, and records every decision. The evaluation runs on SWE-rebench through Harbor.

Status: planning. The implementation plan is in [`docs/superpowers/plans/2026-12-06-routed-harness.md`](docs/superpowers/plans/2026-12-06-routed-harness.md).

Pinned platform: Pi `@earendil-works/pi-coding-agent@1.8.0`, Harbor `0.28.0`.
