import { agentDisplayName, agentProblem, type AgentIndexRow } from './model'

export interface ConversationActivity {
  agent_id: string
  session_id?: string
  last_message_at?: string | null
}

export type ActivityByAgent = ReadonlyMap<string, string>
export type MainSessionByAgent = ReadonlyMap<string, string>

const stamp = (value: string | null | undefined) => {
  const at = value ? Date.parse(value) : Number.NaN
  return Number.isNaN(at) ? 0 : at
}

export const activityByAgent = (rows: readonly ConversationActivity[]): ActivityByAgent =>
  new Map(
    rows
      .filter((row) => Boolean(row.last_message_at))
      .map((row) => [row.agent_id, row.last_message_at ?? '']),
  )

export const mainSessionByAgent = (rows: readonly ConversationActivity[]): MainSessionByAgent =>
  new Map(rows.flatMap((row) => (row.session_id ? [[row.agent_id, row.session_id] as const] : [])))

export const panelSessionFor = (
  agentId: string,
  reported: { agentId: string; sessionId: string | null } | null,
  urlSession: string | undefined,
  mainSessions: MainSessionByAgent,
): string | null =>
  reported?.agentId === agentId
    ? reported.sessionId
    : (urlSession ?? mainSessions.get(agentId) ?? null)

export const latestActivity = (...sources: ActivityByAgent[]): ActivityByAgent => {
  const out = new Map<string, string>()
  for (const source of sources)
    for (const [agentId, at] of source)
      if (stamp(at) > stamp(out.get(agentId))) out.set(agentId, at)
  return out
}

export const lastActivity = (agent: AgentIndexRow, activity: ActivityByAgent): number =>
  Math.max(stamp(activity.get(agent.id)), stamp(agent.updated_at))

export function byRecentActivity(
  agents: readonly AgentIndexRow[],
  activity: ActivityByAgent,
  brand: string,
): AgentIndexRow[] {
  return [...agents].sort(
    (x, y) =>
      lastActivity(y, activity) - lastActivity(x, activity) ||
      agentDisplayName(x, brand).localeCompare(agentDisplayName(y, brand), undefined, {
        sensitivity: 'base',
      }),
  )
}

export const simpleListOrder = (
  agnes: AgentIndexRow | undefined,
  agents: readonly AgentIndexRow[],
  activity: ActivityByAgent,
  brand: string,
): AgentIndexRow[] => [...(agnes ? [agnes] : []), ...byRecentActivity(agents, activity, brand)]

export const needsYouMark = agentProblem
