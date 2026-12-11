# Held-out tasks

The course staff sent the held-out list on Friday 2026-12-11. It arrived here at about 12:35 UTC. The
staff gave every team the same five tasks from the SWE-rebench leaderboard dataset on Harbor
(`swe-rebench/swe-rebench-leaderboard`). The brief describes a draw of 20 tasks per team; this list
replaces that draw.

| # | Task | Harbor hub |
|---|---|---|
| 1 | `nesquena__hermes-webui-330_interface` | https://hub.harborframework.com/tasks/swe-rebench/nesquena__hermes-webui-330_interface |
| 2 | `pyinfra-dev__pyinfra-1679_interface` | https://hub.harborframework.com/tasks/swe-rebench/pyinfra-dev__pyinfra-1679_interface |
| 3 | `copier-org__copier-2646` | https://hub.harborframework.com/tasks/swe-rebench/copier-org__copier-2646 |
| 4 | `olofk__fusesoc-776_interface` | https://hub.harborframework.com/tasks/swe-rebench/olofk__fusesoc-776_interface |
| 5 | `sigma67__ytmusicapi-909_interface` | https://hub.harborframework.com/tasks/swe-rebench/sigma67__ytmusicapi-909_interface |

The same list, one task per line, is in `tasks/heldout.txt`; `scripts/run_config.py` reads it from there.
None of the five is in the tuning set (`tasks/tuning.txt`).

## What was fixed before the list arrived

- **Best configuration:** D (plugin, engine 1), committed in `config/best.json` at 10:19 UTC (commit `4c38874`).
- **Plugin and policy:** frozen at commit `3c2cdbc` (10:24 UTC): plugin 0.2.1, policy 1.2.0. Tag
  `frozen-v1` points at that commit. Nothing in `plugin/`, `policy/`, `config/` or `harbor_ext/` has changed
  since then. `run_config.py` refuses any held-out run if those paths differ from the tag, or if this
  file was not committed after it.

## Runs on the held-out set

Configurations A (pinned to the strongest model), B (pinned to the cheapest) and D (the best
configuration). Each runs once per task, giving 15 runs, all on local Docker with the NVIDIA pool
described in the README.

With five tasks, a paired comparison against A can only detect large differences. The results report
the confidence intervals as computed, however wide they are.
