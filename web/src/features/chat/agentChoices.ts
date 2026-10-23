import type { PickerAgent, SessionRow } from './api'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { ownershipOf } from './agentIdentity'

export const DEFAULT_AGENT_HINT = 'The general chat — delegates to your other agents'
export const NO_AGENT_MATCH = 'No agent matches that.'
export const AGENT_REFUSAL_COPY = 'Agent unavailable or you lack access.'

export type SessionRecency = Pick<SessionRow, 'agent_id' | 'last_message_at' | 'started_at'>

export interface AgentChoice {
  id: string | null
  key: string | null
  label: string
  hint: string
  group: 'default' | 'own' | 'shared'
  haystack: string
}

export interface AgentGroups {
  entry: AgentChoice | null
  own: AgentChoice[]
  shared: AgentChoice[]
}

const labelOf = (agent: PickerAgent) => agent.name || 'Untitled agent'

const ownerOf = (agent: PickerAgent) => agent.owner_name || ownershipOf(agent)?.owner_name || ''

export const postKey = (agent: PickerAgent) =>
  agent.mine === false ? agent.id : (agent.slug ?? null)

const usable = (agent: PickerAgent) =>
  Boolean(agent.slug) && (agent.status === 'ready' || agent.is_default === true)

export const rankByRecency = (
  agents: readonly PickerAgent[],
  sessions: readonly SessionRecency[],
): PickerAgent[] => {
  const lastSeen = new Map<string, string>()
  for (const session of sessions) {
    if (!session.agent_id) continue
    const at = session.last_message_at || session.started_at || ''
    const previous = lastSeen.get(session.agent_id)
    if (previous === undefined || at > previous) lastSeen.set(session.agent_id, at)
  }
  return agents.slice().sort((a, b) => {
    const av = lastSeen.get(a.id)
    const bv = lastSeen.get(b.id)
    if (av && bv) return av < bv ? 1 : av > bv ? -1 : 0
    if (av) return -1
    if (bv) return 1
    return 0
  })
}

const own = (agent: PickerAgent): AgentChoice => ({
  id: agent.id,
  key: postKey(agent),
  label: labelOf(agent),
  hint: agent.role ?? '',
  group: 'own',
  haystack: `${labelOf(agent)} ${agent.role ?? ''}`.toLowerCase(),
})

const shared = (agent: PickerAgent): AgentChoice => ({
  id: agent.id,
  key: postKey(agent),
  label: labelOf(agent),
  hint: ownerOf(agent),
  group: 'shared',
  haystack: `${labelOf(agent)} ${agent.role ?? ''} ${ownerOf(agent)}`.toLowerCase(),
})

export const agentGroups = (
  agents: readonly PickerAgent[],
  sessions: readonly SessionRecency[],
  brand: string,
  query: string,
): AgentGroups => {
  const keep = (choice: AgentChoice) => matchesAllTerms(choice.haystack, query)
  const ready = agents.filter(usable)
  const named = ready.filter((a) => a.is_default !== true)
  const entry: AgentChoice = {
    id: null,
    key: null,
    label: brand,
    hint: DEFAULT_AGENT_HINT,
    group: 'default',
    haystack: brand.toLowerCase(),
  }
  return {
    entry: keep(entry) ? entry : null,
    own: rankByRecency(
      named.filter((a) => a.mine === true),
      sessions,
    )
      .map(own)
      .filter(keep),
    shared: rankByRecency(
      named.filter((a) => a.mine === false),
      sessions,
    )
      .map(shared)
      .filter(keep),
  }
}

export const hasChoice = (groups: AgentGroups) => groups.own.length + groups.shared.length > 0

export const groupSize = (groups: AgentGroups) =>
  (groups.entry ? 1 : 0) + groups.own.length + groups.shared.length
