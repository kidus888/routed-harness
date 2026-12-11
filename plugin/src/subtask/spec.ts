// The spec a sub-task child receives: the only context it gets. The child does
// not see the parent's conversation, so the spec must stand on its own: what to
// do, how to tell it is done, which files matter, and the last error if any.

export interface SubtaskRequest {
  goal: string;
  /** How the child (and the parent) can tell the sub-task is done. */
  acceptance: string;
  files?: string[];
  /** The parent's last relevant error output; truncated to its last LAST_ERROR_CHARS characters. */
  lastError?: string;
}

const GOAL_CHARS = 4000;
const LAST_ERROR_CHARS = 2000;
const MAX_FILES = 30;

export function buildSpec(req: SubtaskRequest, floorsInEffect: string[]): string {
  const parts = [
    "You are doing one sub-task of a larger software task in this repository. You only see this spec.",
    "Do the goal, check it with the acceptance check, then reply with a short report: what you did, what you found, and whether the check passed.",
    "",
    "## Goal",
    req.goal.trim().slice(0, GOAL_CHARS),
    "",
    "## Acceptance check",
    req.acceptance.trim().slice(0, GOAL_CHARS),
  ];
  const files = (req.files ?? []).map((f) => f.trim()).filter(Boolean).slice(0, MAX_FILES);
  if (files.length) parts.push("", "## Files", ...files.map((f) => `- ${f}`));
  if (req.lastError?.trim()) parts.push("", "## Last error (truncated)", "```", req.lastError.trim().slice(-LAST_ERROR_CHARS), "```");
  if (floorsInEffect.length) parts.push("", "## Policy floors in effect", ...floorsInEffect.map((f) => `- ${f}`));
  return parts.join("\n");
}
