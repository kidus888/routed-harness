# Known gaps

Everything I know of that is missing, weaker than the brief asks, or could mislead a reader. Each
item says where it shows and what it changes.

## The evaluation

1. **The held-out set has five tasks, not twenty.** The course staff sent the same five tasks to
   every team (`HELDOUT.md`), replacing the brief's draw of 20. A paired comparison on five tasks
   can only detect a very large pass-rate drop (`RESULTS.md` states the number). Nothing about
   routing's effect on pass rate can be claimed from the held-out set alone.
2. **The held-out tasks are not newer than the tuning tasks.** The brief expected them from the
   newest window (15 May to 1 July 2026). They were created 12 April to 7 May 2026, inside the period
   the tuning set was drawn from (`TUNING.md`). So they test the policy on unseen tasks, not on newer
   ones.
3. **Fewer repeats than the brief asks.** The brief asks for A and the best configuration three
   times per tuning task. The NVIDIA free API's rate limits and one laptop allowed about one valid
   trial per task and configuration. Intervals in `RESULTS.md` are over tasks, with each task's
   trials averaged.
4. **Configuration C (pi-jev-router) was not run.** It is optional in the brief.
5. **Configuration F ran on fewer than 10 tasks, or not at all** (see `RESULTS.md` for what ran).
   F was added to `scripts/run_config.py` on 2026-12-11, after the frozen tag.
6. **The injection test ran with a turn cap of 8** (`--ak max_turns=8`), so its pass/fail results
   say little; only its routing decisions matter.
7. **Configurations did not run under identical conditions.** The runs shared one laptop (4 CPUs)
   with up to four at a time, and the NVIDIA API refused many requests with HTTP 429 (S1 in
   `FAILURES.md`). Pi retried them with waits of up to 60 s, so wall-clock times include waiting,
   and depend on what else was running.
8. **Configuration A did not run on one plugin version.** A-01 to A-05 ran plugin 0.1.0 (policy
   1.1.0), A-06 plugin 0.2.0, the rest 0.2.1 (column `plugin_version` in `results/trials.csv`). In
   A, routing is off, so the plugin only records usage; the model, effort and prompts are the same.
   All D and held-out runs used plugin 0.2.1 and policy 1.2.0.

9. **A trial Harbor ended with an exception counts as invalid and is re-run, whatever the cause.**
   That includes `AgentTimeoutError` (A-07, flax): the agent ran past the task's time limit, which
   429 waits may explain but a slow agent could too. The rule was set before the tuning runs and
   applies to every configuration (`scripts/analysis/trial_health.py`); invalid trials are listed in
   `FAILURES.md`.

## Costs

10. **Nothing was paid; every cost is an estimate.** The NVIDIA free API charges $0. "Published
   prices" are the same models' prices on other services (`config/prices.json`); the small model's
   price comes from third-party listings, not from poolside. "Repriced at the reference model" prices
   all tokens at Claude Sonnet 5.5's list prices, the model assumed to be what Copperline runs. It
   measures token volume; it does not show routing's saving, because it prices both tiers alike.
11. **NVIDIA's cache behaviour is partly assumed.** The cache lifetime in `config/prices.json`
    (300 s) is a placeholder; NVIDIA publishes none. On an early test host, cache reads came in fixed
    blocks rather than whole prefixes (`experiments/NOTES.md`). The estimates still matched reported
    usage closely in the tuning runs (`DESIGN.md`).
12. **Whether changing effort keeps the cache was not measured.** The price sheet assumes it does
    on NVIDIA (`effortBustsCache: false`).
13. **The receipt's "pinned to A's model" figure is an estimate** that replays the same calls on the
    large model with a warm cache. A pinned run would take other turns.

## The plugin

14. **The sub-task level is built but unused.** In every graded run the agent never called the
    `delegate` tool, even after a nudge in its tool description (plugin 0.2.1). The level is tested
    in unit tests and one live container run (`experiments/container/delegate-check-0940/`), not in
    a graded run, so its costs in `DESIGN.md` are not measured on tasks.
15. **The text floor is a substring match.** `auth/` also matches `oauth/`, and `security/` matches
    links such as `github.com/…/security/advisories`. That raises the tier when it need not (the safe
    direction, at a cost). It also means a task that names no path but is about authentication gets
    no floor until the agent touches such a path.
16. **The small model sometimes writes a tool call as text.** Pi then takes it as the final answer
    and ends the run (D-05, `FAILURES.md`). The plugin does not detect it. Routing more calls to the
    small model raises the risk.
17. **The step-down rule depends on visible tests.** If the agent never runs the tests,
    `require_tests_passing` keeps it on the large model to the end (`experiments/NOTES.md`, policy
    finding 2).
18. **The replay tool, as frozen, miscounts turns when requests were retried.** Pi's session file
    keeps the error replies to refused requests; the replay counts them as turns. The fix is outside
    the frozen plugin: `scripts/analysis/replay_policy.py` drops them first (`REPLAY.md`).
19. **The mid-run `pi.setModel()` probe on a real model was not run.** Routing uses a virtual model,
    whose `route()` runs before every request, so it does not depend on it (`DESIGN.md`).

## Process

20. **Scripts changed after the frozen tag.** The final brief says changes after the tag touch only
    reports, run outputs and traces. Nothing under `plugin/`, `policy/`, `config/` or `harbor_ext/`
    changed (`git diff frozen-v1 -- plugin policy config harbor_ext` is empty), but these did:
    - `scripts/run_config.py` and `scripts/run_queue.py`: waiting out a busy API, a 10 GB disk rule,
      the `--extra-instruction-path` option for the injection test, and configuration F;
    - new analysis scripts in `scripts/analysis/` (collect, stats, replay, incidents) and their tests.
    None of them changes what the agent or the router does in a run.
21. **The best configuration was named in `config/best.json`, not in `RESULTS.md`, before the list
    arrived** (commit `4c38874`, 10:19 UTC on 2026-12-11; the held-out list arrived about 12:35 UTC).
    `RESULTS.md` did not exist then.
22. **D was named best on very little evidence.** At the time, D had one finished tuning run on
    plugin 0.2.1 and E had none through Harbor (`config/best.json` lists what was known).
23. **Two early D runs on plugin 0.2.0 are left out** of the tuning results
    (`runs/smoke/D-v0.2.0-before-nudge/`), because the plugin changed before the tuning pass.
