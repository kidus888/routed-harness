# Frontier log

## Week 1 (2026-12-06 to 12-12): NVIDIA's free API, with Nemotron 3 Ultra and Laguna XS 2.1

**What it is.** NVIDIA's hosted, OpenAI-compatible API (`integrate.api.nvidia.com`), free to call
and rate limited. It serves `nvidia/nemotron-3-ultra-550b-a55b`, my large tier, and
`poolside/laguna-xs-2.1`, my small tier. I had not used the API or either model before. It became
the whole pool on 2026-12-10, when the OpenRouter account could not be funded.

**The real work.** Every graded run of this project: 155 trials of configurations A to F, 12,274
model requests (`results/trials.csv`, `results/calls.csv`).

**Better.**

- It cost nothing: $0 paid for every run, against about $22.71 at the two models' published prices
  elsewhere (an estimate).
- It worked as an ordinary OpenAI-compatible provider in Pi and, through LiteLLM, in mini-swe-agent
  (configuration F). With both tiers on one provider and API, a switch never changed the tool or
  reasoning format.
- Prompt caching needed no set-up: the cache hit rate was 93% for A and D on the tuning set
  (`RESULTS.md`).
- The small model was a usable tier: alone it solved 7 of 20 tuning tasks against the large model's
  11, and the router ran 60% of its answered tuning calls on it with the same pass rate as A.

**Worse.**

- Rate limits: 44% of the large model's requests (3,188 of 7,278) and 20% of the small model's
  (999 of 4,996) failed, mostly with HTTP 429. 22 trials ran out of 429 retries and had to be run
  again, and every latency figure for the large model includes those waits.
- It reports no cost and publishes no cache lifetime, so every cost in this repository is an
  estimate and the cache lifetime is a placeholder (`KNOWN_GAPS.md`, items 10 and 11).
- Laguna sometimes wrote a tool call as plain text, which Pi took as the final answer. That ended 8
  small-model trials, including the held-out task the router lost (`FAILURES.md` P7).
- Both models come through one provider, where the brief asks for two (`KNOWN_GAPS.md` item 26).
