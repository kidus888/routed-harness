#!/usr/bin/env node
// Fake LLM provider for testing the router with no API credit.
//
// Speaks the OpenAI Chat Completions streaming protocol, so Pi talks to it
// through its real openai-completions client (message conversion, tool calls,
// usage parsing). Replies follow a fixed script indexed by how many assistant
// messages the request already contains, so any model gives the same reply and
// only the routing differs.
//
// It simulates a prompt cache per model:
//   - cached tokens = the part of this request's prefix that matches the
//     previous request to the same model, if that was less than FAKE_TTL_S ago;
//   - models whose id starts with "big" bill explicit cache writes
//     (cache_write_tokens = every uncached prompt token, like Anthropic);
//     others cache automatically with no write (like OpenAI).
// Every request is logged to FAKE_LOG (JSONL) as the "provider-side" truth.
//
// Usage: node server.mjs <port> <scenario>   (scenarios: fix-bug)
import { appendFileSync } from "node:fs";
import { createServer } from "node:http";

const PORT = Number(process.argv[2] ?? 8787);
const SCENARIO = process.argv[3] ?? "fix-bug";
const TTL_S = Number(process.env.FAKE_TTL_S ?? 300);
const LOG = process.env.FAKE_LOG;
const DELAY = { big: Number(process.env.FAKE_DELAY_BIG_MS ?? 300), mini: Number(process.env.FAKE_DELAY_MINI_MS ?? 100) };

const tok = (s) => Math.ceil(s.length / 4);
const TEST = "python3 -m unittest -q 2>&1";

const SCENARIOS = {
  // A bug in calc.add. Two failing test runs (→ step up), read, edit, tests
  // pass, three calm turns (→ step down is considered), then a final answer.
  "fix-bug": [
    { think: "Run the tests first to see what fails.", tool: "bash", args: { command: TEST } },
    { think: "Still failing; run again with the same command to confirm it is deterministic.", tool: "bash", args: { command: TEST } },
    { think: "Look at the implementation.", tool: "read", args: { path: "calc.py" } },
    { think: "add() subtracts. Fix it.", tool: "edit", args: { path: "calc.py", edits: [{ oldText: "return a - b", newText: "return a + b" }] } },
    { think: "Re-run the tests.", tool: "bash", args: { command: TEST } },
    { think: "Check the tree.", tool: "bash", args: { command: "ls" } },
    { think: "Check the tree again.", tool: "bash", args: { command: "ls -la" } },
    { think: "One more look.", tool: "bash", args: { command: "cat calc.py" } },
    { think: "Done.", text: "Fixed: add() returned a - b; it now returns a + b and the tests pass." },
  ],
};

// Per model: per-message keys of the last request and when it was made.
const cache = new Map();

function promptParts(body) {
  // Tools and each message are the units of the prefix.
  const parts = [JSON.stringify(body.tools ?? [])];
  for (const m of body.messages ?? []) parts.push(JSON.stringify({ role: m.role, content: m.content, tool_calls: m.tool_calls, reasoning_content: m.reasoning_content, tool_call_id: m.tool_call_id }));
  return parts;
}

function usageFor(model, parts) {
  const now = Date.now();
  const prompt = parts.reduce((n, p) => n + tok(p), 0);
  const prev = cache.get(model);
  let cached = 0;
  if (prev && (now - prev.at) / 1000 < TTL_S) {
    for (let i = 0; i < Math.min(prev.parts.length, parts.length) && prev.parts[i] === parts[i]; i++) cached += tok(parts[i]);
  }
  cache.set(model, { parts, at: now });
  const explicit = model.startsWith("big");
  return { prompt, cached, write: explicit ? prompt - cached : 0, coldReason: !prev ? "never" : (now - prev.at) / 1000 >= TTL_S ? "idle" : null };
}

function send(res, obj) {
  res.write(`data: ${JSON.stringify(obj)}\n\n`);
}

const server = createServer((req, res) => {
  if (req.method !== "POST" || !req.url.endsWith("/chat/completions")) {
    res.writeHead(404).end();
    return;
  }
  let raw = "";
  req.on("data", (c) => (raw += c));
  req.on("end", async () => {
    const body = JSON.parse(raw);
    const model = body.model;
    const step = (body.messages ?? []).filter((m) => m.role === "assistant").length;
    const script = SCENARIOS[SCENARIO];
    const reply = script[Math.min(step, script.length - 1)];
    const u = usageFor(model, promptParts(body));
    const out = tok(reply.think) + tok(reply.text ?? JSON.stringify(reply.args ?? {}));
    if (LOG) appendFileSync(LOG, JSON.stringify({ ts: new Date().toISOString(), model, step, promptTokens: u.prompt, cachedTokens: u.cached, cacheWriteTokens: u.write, outputTokens: out, coldReason: u.coldReason, messages: body.messages?.length }) + "\n");
    await new Promise((r) => setTimeout(r, model.startsWith("big") ? DELAY.big : DELAY.mini));

    res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
    const id = `chatcmpl-fake-${Date.now()}`;
    const chunk = (delta, finish = null) => send(res, { id, object: "chat.completion.chunk", model, choices: [{ index: 0, delta, finish_reason: finish }] });
    chunk({ role: "assistant", reasoning_content: reply.think });
    if (reply.tool) {
      chunk({ tool_calls: [{ index: 0, id: `call_${step}_${Date.now()}`, type: "function", function: { name: reply.tool, arguments: JSON.stringify(reply.args) } }] });
      chunk({}, "tool_calls");
    } else {
      chunk({ content: reply.text });
      chunk({}, "stop");
    }
    send(res, {
      id, object: "chat.completion.chunk", model, choices: [],
      usage: {
        prompt_tokens: u.prompt, completion_tokens: out, total_tokens: u.prompt + out,
        prompt_tokens_details: { cached_tokens: u.cached, cache_write_tokens: u.write },
      },
    });
    res.write("data: [DONE]\n\n");
    res.end();
  });
});

server.listen(PORT, "127.0.0.1", () => console.error(`fake provider on http://127.0.0.1:${PORT} (scenario ${SCENARIO}, ttl ${TTL_S}s)`));
