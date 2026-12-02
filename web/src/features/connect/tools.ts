import type { HomeAgent } from '../home/api'

export type ToolChoice = 'claude' | 'claude-code' | 'other' | 'terminal'

export interface ToolSelection {
  choice: ToolChoice
  other: string | null
}

const CLAUDE_IDS = new Set(['claude', 'claude-ai', 'claude-desktop'])
const OWN_CHOICE_IDS = new Set([...CLAUDE_IDS, 'claude-code'])

export function otherTools(agents: HomeAgent[]): HomeAgent[] {
  return agents.filter((agent) => agent.connect_guide && !OWN_CHOICE_IDS.has(agent.id))
}

export function hasClaudeConnector(agents: HomeAgent[]): boolean {
  return agents.some((agent) => CLAUDE_IDS.has(agent.id))
}

export function selectionFor(tool: string | null, agents: HomeAgent[]): ToolSelection {
  const others = otherTools(agents)
  const fallback = others[0]?.id ?? null
  if (tool === 'cli') return { choice: 'terminal', other: fallback }
  if (tool === 'claude-code') return { choice: 'claude-code', other: fallback }
  if (tool && others.some((agent) => agent.id === tool)) return { choice: 'other', other: tool }
  return { choice: hasClaudeConnector(agents) ? 'claude' : 'claude-code', other: fallback }
}
