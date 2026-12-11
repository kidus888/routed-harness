import type { ModelThinkingLevel } from "@earendil-works/pi-ai";
import type { ModelRouteReason } from "@earendil-works/pi-coding-agent";

export type Effort = ModelThinkingLevel;
export type Reason = ModelRouteReason | "subtask";

export interface TierSpec {
  name: string;
  provider: string;
  modelId: string;
  defaultEffort: Effort;
  contextWindow: number;
}

export interface RouteChoice {
  tier: string;
  provider: string;
  modelId: string;
  effort: Effort;
}

export interface SessionFeatures {
  turnIndex: number;
  prefixTokens: number;
  newTokens: number;
  failedCommandsLast3: number;
  failingTestsSeen: boolean;
  testsNowPassing: boolean;
  /** Most successful edits to one file in the last 8 turns (SAME_FILE_WINDOW_TURNS). */
  maxEditsSameFile: number;
  /** Trailing turns with no successful edit, no drop in failing tests and no new successful tool call. */
  turnsWithoutProgress: number;
  calmTurns: number;
  touchedPaths: string[];
  taskText: string;
  thinkingBlocksFromOtherModels: number;
}

export interface Advice {
  engine: string;
  tier: string;
  effort: Effort;
  confidence: number;
  rationale: string;
  latencyMs: number;
  error?: string;
}

export interface EngineInput {
  features: SessionFeatures;
  current?: RouteChoice;
  reason: Reason;
  tiers: readonly TierSpec[];
}

export interface CacheState {
  warm: boolean;
  ageS: number | null;
  ttlS: number;
  resetReason?: "compaction" | "idle" | "never" | "switch";
  /** Prompt tokens held in this cache (the prompt size when it was last used); undefined = unknown, assume the whole prefix. */
  cachedTokens?: number;
}

export interface CostEstimate {
  prefixTokens: number;
  newTokens: number;
  expectedOutputTokens: number;
  cacheCurrent: CacheState;
  cacheNext: CacheState;
  stayUsd: number | null;
  switchUsd: number | null;
  perCallSavingUsd: number | null;
  paybackCalls: number | null;
}

export interface Decision {
  id: string;
  choice: RouteChoice;
  previous?: RouteChoice;
  switched: boolean;
  rulesFired: string[];
  floorsApplied: string[];
  advice: Advice;
  estimate: CostEstimate;
  summary: string;
}
