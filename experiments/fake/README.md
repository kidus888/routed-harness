# Fake provider: test the router in a real Pi session with no API credit

`server.mjs` speaks the OpenAI Chat Completions streaming protocol, so Pi uses its real
`openai-completions` client. It replays a fixed script of replies (tool calls and a final answer)
and simulates a per-model prompt cache: the prefix shared with that model's previous request is a
cache read if it is less than `FAKE_TTL_S` (300) seconds old. `big` bills explicit cache writes
(like Anthropic); `mini` caches automatically (like OpenAI). Every request is logged to
`provider.jsonl`.

    experiments/fake/run.sh /tmp/fake-run                 # routed (rules engine)
    ROUTER_MODE=off experiments/fake/run.sh /tmp/fake-off  # pinned to big
    python3 scripts/analysis/estimate_check.py /tmp/fake-run/trace

Pi runs with an isolated config dir (`PI_CODING_AGENT_DIR`) and a cleared environment, so no real
keys are used. The scripted commands only touch a temporary workspace.

What it tests: plugin loading, routed/auto selection, per-call routing, signals (failed commands,
tests, calm turns), step up and step down, cross-provider switches and dropped thinking blocks,
cache tracking, stay/switch estimates against "reported" usage, the receipt, routing off.
What it cannot test: real token counts (the fake counts chars/4, as the plugin's fallback does),
real cache lifetimes and prices, model quality.

## Results, 2026-12-07 (scenario fix-bug, 9 calls)

| Run | Calls on mini / big | Switches | Cost | Cache hit rate |
|---|---|---|---|---|
| routed | 5 / 4 | 2 (step up at call 3, step down at call 7) | $0.0131 | 76.2% |
| routing off | 0 / 9 | 0 | $0.0180 | 87.6% |

Two bugs found and fixed:

1. **Partial cache on the model switched back to.** The estimate assumed `mini` held the whole
   3.9k-token prefix when the router stepped down at call 7, so it predicted the switch was nearly
   free. `mini` had last run at call 2 and held only 3,416 tokens, which is what the fake reported.
   The cache tracker now stores the prompt size each cache holds. After the fix both switches are
   estimated within 2% of the reported cost (median |error| over all calls 7%).
2. **The receipt's pinned estimate was biased upward.** It repriced the routed run's tokens at
   `big`'s prices, charging the pinned model for cache misses that only the switches caused:
   $0.0247 against $0.0180 for the real pinned run. It now replays the calls on the pinned model
   with its cache kept warm: $0.0179.
