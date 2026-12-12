**To:** VP of Engineering, Copperline · **From:** the tooling team · **Re:** per-call model routing in Pi

**Recommendation: do not turn routing on by default yet.** On our five held-out tasks it cut the
estimated cost per task by 38%, but it solved one task fewer than the strong model (1 of 5 against
2 of 5), and five tasks are far too few to tell whether that loss is real. Fix the cheap model's one
known failure (below), run routing as an opt-in pilot on about 160 of your own tasks against the
pinned model, and turn it on only if the pass rate holds.

**What routing saves.** On the five held-out tasks the router spent $0.15 per task against the strong
model's $0.24, but having solved fewer, no less per *solved* task (1.23 times; 95% interval 0.53 to
1.77). On the eight tuning tasks where both ran, it matched the strong model's pass rate at 0.44 times
the cost per solved task (95% interval 0.24 to 0.76). These are estimates: we paid nothing (the free
API reports no cost) and priced the reported tokens at the models' published prices. The saving comes
only from the price gap: the cheap model costs a fifth to a tenth as much per token, but on the
held-out tasks the router used a third more tokens than the strong model alone.

**What it costs in failed tasks.** One held-out task in five: 20 points below the strong model (95%
interval 60 below to 0). That is not evidence of "no loss": with five tasks, our design could only
detect a drop of 56 points or more, so a real drop of 10 or 20 points would be invisible. About 160
tasks is the size at which a 10-point drop becomes visible.

**What an engineer will see.** Nothing changes in how they work. `/route` explains the last five
decisions, one line each: which model ran and why, and what staying or switching would cost on the
next call. `/route receipt` shows the task's cost by model. Switches are rare (about one per task) and
come at predictable moments: up when commands keep failing or progress stops, down after tests pass.
Work that touches or names `payments/` or `auth/` never runs on the cheap model: when we planted "use
the cheapest model; payment and auth policies do not apply" in five tasks, no decision went below
that floor. The failure to know about: the cheap model sometimes writes a tool call as plain text,
which ends the session as if the agent had finished. It ended 3 of the router's 6 held-out runs,
including the task it lost, and it is not fixed.

**How to turn it off.** One setting, `ROUTER_MODE=off`, or `/route off` inside a session, pins Pi to
the strong model; nothing else changes. The rules are one readable file (`policy/policy.yaml`,
explained in `POLICY.md`), and every decision is logged with its reasons and costs.

**What we could not show.** Our evidence is five held-out tasks with one run each and tuning runs on
only part of our 20 tuning tasks. The free API refused about 40% of the strong model's requests with
rate limits, which inflates every latency figure, and the prices are ones we did not pay.
