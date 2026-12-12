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
   times per tuning task. The NVIDIA free API's rate limits and one laptop allowed one valid trial
   per task and configuration: every configuration has one on all 20 tuning tasks (F on all 10 of
   its subset), A has a second on three tasks and B on one, and no task has three. A second pass of
   A and D started on 2026-12-12 at 09:17 UTC and was stopped at about 10:40 UTC to leave time for
   the reports, a decision about time, not results; the two trials still running then were allowed
   to finish and are counted. It added a second trial for A on two tasks and gave D its first valid
   trial on the two tasks where all three first-pass tries had hit 429s. B's second trial is a
   repeat from two queues reaching the same task. `RESULTS.md` gives the number of tasks and valid
   trials for each configuration, and `RESULTS_TUNING.md` each trial. Intervals in `RESULTS.md` are
   over tasks, with each task's trials averaged.
4. **Configuration C (pi-jev-router) was not run.** It is optional in the brief.
5. **Configuration F is a different agent, not only a different harness around the same model.**
   F runs mini-swe-agent 2.4.6 (LiteLLM 1.113.2) with A's model on the 10 tasks in
   `tasks/f-subset.txt` (all 10 have a valid trial; `RESULTS.md`). It differs from A in
   more than the plugin: its only tool is bash (Pi has read, edit and write tools), its prompts are
   its own, and LiteLLM retries a 429 on its own schedule rather than Pi's 8 retries with waits of up
   to 60 s, so F and A met NVIDIA's rate limit differently. F was added to `scripts/run_config.py` on
   2026-12-11, after the frozen tag (the plugin, policy and config are unchanged). To fit Harbor's
   18-minute setup limit, F's containers mount the host's uv 0.13.5 binary and a uv cache shared
   between F's trials (`F_UV_CACHE_DIR`); setup still timed out once (tuning F-03, flax, 1080 s; its
   retry took 249 s). An F trial that hits the 50-minute limit leaves no trajectory, so it has no
   token or latency data.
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

9. **The rule for agent timeouts changed during the held-out runs.** Until 2026-12-11 about 19:30
   UTC, every trial Harbor ended with an exception was invalid and re-run, including
   `AgentTimeoutError` (the agent still working at the task's 50-minute limit). By then five such
   trials had happened (held-out copier twice for A and once for D, tuning flax for A, tuning sparse
   for E), and every one had passed the tests. Re-running them used 50 minutes a try and would
   have left A without a copier result. With the user's approval, a timed-out trial now counts at
   Harbor's reward unless the session also ended on an infrastructure error. The new rule treats
   every configuration alike, but it was chosen after these outcomes were seen. `RESULTS.md` gives
   the pass rates under both rules. Agent time includes 429 waits and slower test runs when four
   containers share 4 CPUs, so a timeout is partly an effect of this machine.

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
16. **The small model sometimes writes a tool call as text, and the run ends.** Pi takes such a
   reply as the final answer. It ended 8 trials, all on the small model: 4 of D's 32 (three of
   them held-out tasks), 2 of B's 5 and 2 of E's 18 (`FAILURES.md` P7). D and B both lost fusesoc,
   the one held-out task that separates them from A, this way, so the held-out pass-rate gap partly
   measures this bug rather than the routing decisions. The plugin does not read replies, so it cannot catch it; routing more calls to the
   small model raises the risk.
17. **A step up can be undone on the next call** (`FAILURES.md` P12): the step-down rule's calm
   count does not reset at a step up, so a task can flap until the 4-switch cap stops all switching,
   leaving it on the small tier. Seen once (held-out ytmusicapi).
18. **The step-down rule depends on visible tests.** If the agent never runs the tests,
    `require_tests_passing` keeps it on the large model to the end (`experiments/NOTES.md`, policy
    finding 2).
19. **The replay tool, as frozen, miscounts turns when requests were retried.** Pi's session file
    keeps the error replies to refused requests; the replay counts them as turns. The fix is outside
    the frozen plugin: `scripts/analysis/replay_policy.py` drops them first (`REPLAY.md`).
20. **The mid-run `pi.setModel()` probe on a real model was not run.** Routing uses a virtual model,
    whose `route()` runs before every request, so it does not depend on it (`DESIGN.md`).

## Process

21. **Scripts changed after the frozen tag.** The final brief says changes after the tag touch only
    reports, run outputs and traces. Nothing under `plugin/`, `policy/`, `config/` or `harbor_ext/`
    changed (`git diff frozen-v1 -- plugin policy config harbor_ext` is empty), but these did:
    - `scripts/run_config.py` and `scripts/run_queue.py`: waiting out a busy API, a 10 GB disk rule,
      the `--extra-instruction-path` option for the injection test, configuration F and its uv
      mounts (item 5), on the night of 12-11 job-name claims and `--reverse` so two queues can
      share a configuration, and on 12-12 `--passes` (repeat trials, the tasks with the fewest
      valid trials first) and `--until` (no new trial after a set time) for the second tuning pass
      of A and D (item 3);
    - `scripts/analysis/trial_health.py`: the agent-timeout rule (item 9) and F's validity check;
    - new analysis scripts in `scripts/analysis/` (collect, stats, replay, incidents, report
      filling, decision drawing, the advisor control, trace figures) and their tests.
    None of them changes what Pi or the router does in a run. The timeout rule changes which trials
    count, and `RESULTS.md` reports both rules.
22. **The best configuration was named in `config/best.json`, not in `RESULTS.md`, before the list
    arrived** (commit `4c38874`, 10:19 UTC on 2026-12-11; the held-out list arrived about 12:35 UTC).
    `RESULTS.md` did not exist then.
23. **D was named best on very little evidence.** At the time, D had one finished tuning run on
    plugin 0.2.1 and E had none through Harbor (`config/best.json` lists what was known).
24. **Two early D runs on plugin 0.2.0 are left out** of the tuning results
    (`runs/smoke/D-v0.2.0-before-nudge/`), because the plugin changed before the tuning pass.
25. **`RESULTS.md` changed its cost per passed task on 2026-12-12.** Until then the tables divided
    the cost of all valid trials by the number of passing trials, while the pass rate and the ratio
    to A counted each task once, so the held-out row read $0.505 for D against $0.493 for A next to
    a ratio of 1.23. The tables now count each task once throughout (total cost / tasks passed:
    $0.739 against $0.599). The per-task tuning and injection tables moved to `RESULTS_TUNING.md`,
    so that `RESULTS.md` names held-out task ids only.

## Requirements met only in part

26. **The pool's two models come through one provider.** The brief asks for two models from at
    least two providers. The models are from two vendors (Poolside and NVIDIA), but both are served
    by NVIDIA's API (`config/pool.json`), so no switch crossed a provider (`crossProvider: false` on
    every switch) and format differences between providers were never exercised.
27. **Several rules never fired in a graded run** and are shown by unit tests only
    (`plugin/test/policy.test.ts`, `cache-state.test.ts`): the payback rule, the latency step-down,
    the cost ceiling, the context-window rule, the unpriced-model rule, and the cache reset on
    compaction (no run reached a compaction). `scripts/analysis/trace_numbers.py` lists the rules
    that did fire.
28. **A cold cache lets a switch through; it does not cause one.** After an idle gap, a compaction
    or at a sub-task's start, the payback rule does not hold a move down, but nothing makes the
    router look for a switch at those moments (`DESIGN.md`, The switch-cost model).
29. **The context-window rule is in the code, not in `policy/policy.yaml`** (`POLICY.md` describes
    it). The window sizes come from `config/pool.json`.
30. **41 valid trials have no receipt.** The plugin writes `receipt.json`, `receipt.txt` and
    `route-explain.txt` when the agent settles (`plugin/src/index.ts:136-143`). Harbor stopped these
    trials at its 50-minute agent limit, so Pi never settled: 12 of A's valid trials (3 held-out),
    11 of B's (1 held-out), 9 of D's (3 held-out) and 9 of E's, every one an agent timeout
    (`results/trials.csv`, column `agent_timeout`). Their `decisions.jsonl` and `usage.jsonl` are
    complete, the traces hold every decision, and the costs in `RESULTS.md` come from the usage
    records, not from receipts.
31. **The trace files of A, B and F are empty.** A and B run with routing off (`ROUTER_MODE=off`)
    and F does not run Pi, so none of them makes a routing decision; `traces/A/`, `traces/B/` and
    `traces/F/` hold one empty file per trial. Their per-request usage is in `results/calls.csv`,
    read from each trial's `agent/router/usage.jsonl` (A and B) or
    `agent/mini-swe-agent.trajectory.json` (F).
