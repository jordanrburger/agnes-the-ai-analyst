import { agentDisplayName, agentProblem, type AgentIndexRow } from './model'

export interface ConversationActivity {
  agent_id: string
  agent_slug?: string
  session_id?: string
  last_inbound_at?: string | null
  last_message_preview?: string | null
  last_message_role?: 'user' | 'assistant' | null
  agent_post_seq?: number
  read_seq?: number
  topics?: { session_id: string; title?: string | null; unread: boolean }[]
}

export interface FinishedRun {
  status: string
  finished_at?: string | null
}

export type ActivityByAgent = ReadonlyMap<string, string>
export type ConversationsByAgent = ReadonlyMap<string, ConversationActivity>
export type MainSessionByAgent = ReadonlyMap<string, string>

const FINISHED_RUNS: ReadonlySet<string> = new Set([
  'succeeded',
  'failed',
  'needs_attention',
  'cancelled',
  'expired',
])

const stamp = (value: string | null | undefined) => {
  const at = value ? Date.parse(value) : Number.NaN
  return Number.isNaN(at) ? 0 : at
}

export const mainUnread = (conversation: ConversationActivity | undefined): boolean =>
  (conversation?.agent_post_seq ?? 0) > (conversation?.read_seq ?? 0)

export const readMarker = (conversation: ConversationActivity, unread: boolean): number =>
  unread ? (conversation.agent_post_seq ?? 0) - 1 : (conversation.agent_post_seq ?? 0)

export const conversationsByAgent = (rows: readonly ConversationActivity[]): ConversationsByAgent =>
  new Map(rows.map((row) => [row.agent_id, row]))

export const activityByAgent = (rows: readonly ConversationActivity[]): ActivityByAgent =>
  new Map(
    rows
      .filter((row) => Boolean(row.last_inbound_at))
      .map((row) => [row.agent_id, row.last_inbound_at ?? '']),
  )

export const finishedRunActivity = (
  runsByAgent: ReadonlyMap<string, readonly (FinishedRun | null | undefined)[]>,
): ActivityByAgent => {
  const out = new Map<string, string>()
  for (const [agentId, runs] of runsByAgent)
    for (const run of runs)
      if (run?.finished_at && FINISHED_RUNS.has(run.status))
        if (stamp(run.finished_at) > stamp(out.get(agentId))) out.set(agentId, run.finished_at)
  return out
}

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
  stamp(activity.get(agent.id))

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

const byName = (agents: readonly AgentIndexRow[], brand: string): AgentIndexRow[] =>
  [...agents].sort((x, y) =>
    agentDisplayName(x, brand).localeCompare(agentDisplayName(y, brand), undefined, {
      sensitivity: 'base',
    }),
  )

export const simpleListOrder = (
  agnes: AgentIndexRow | undefined,
  agents: readonly AgentIndexRow[],
  activity: ActivityByAgent,
  brand: string,
  order: 'activity' | 'name' = 'activity',
): AgentIndexRow[] => [
  ...(agnes ? [agnes] : []),
  ...(order === 'name' ? byName(agents, brand) : byRecentActivity(agents, activity, brand)),
]

export const needsYouMark = agentProblem

export interface RowState {
  unread: boolean
  needsYou: ReturnType<typeof agentProblem>
  preview: string | null
}

export const rowState = (
  agent: AgentIndexRow,
  conversation: ConversationActivity | undefined,
): RowState => {
  const text = conversation?.last_message_preview?.trim()
  return {
    unread: mainUnread(conversation),
    needsYou: needsYouMark(agent),
    preview: text ? (conversation?.last_message_role === 'user' ? `You: ${text}` : text) : null,
  }
}
