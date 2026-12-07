// Small builders for synthetic Pi message arrays (shapes from docs/message-types.md, Pi 1.8.0).
import type { Message, Usage } from "@earendil-works/pi-ai";

let n = 0;
const usage0 = (): Usage => ({
  input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0,
  cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
});

export const user = (text: string): Message => ({ role: "user", content: text, timestamp: ++n }) as Message;

export function assistant(
  calls: { name: string; args: Record<string, unknown>; id?: string }[] = [],
  o: { provider?: string; model?: string; thinking?: boolean; usage?: Partial<Usage>; text?: string } = {},
): Message {
  const content: any[] = [];
  if (o.thinking) content.push({ type: "thinking", thinking: "hmm", thinkingSignature: "sig" });
  if (o.text) content.push({ type: "text", text: o.text });
  for (const c of calls) content.push({ type: "toolCall", id: c.id ?? `call${++n}`, name: c.name, arguments: c.args });
  return {
    role: "assistant", content, api: "anthropic-messages", provider: o.provider ?? "anthropic",
    model: o.model ?? "big", usage: { ...usage0(), ...o.usage }, stopReason: calls.length ? "toolUse" : "stop",
    timestamp: ++n,
  } as Message;
}

export function result(callId: string, toolName: string, text: string, isError = false): Message {
  return { role: "toolResult", toolCallId: callId, toolName, content: [{ type: "text", text }], isError, timestamp: ++n } as Message;
}

/** One assistant turn with one tool call and its result. */
export function turn(name: string, args: Record<string, unknown>, out: string, isError = false, o: Parameters<typeof assistant>[1] = {}): Message[] {
  const id = `c${++n}`;
  return [assistant([{ name, args, id }], o), result(id, name, out, isError)];
}
