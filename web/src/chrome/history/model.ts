import type { components } from '../../api/schema'

export type SessionRow = components['schemas']['ChatSessionRow']
export type SessionStatus = components['schemas']['SessionStatusSnapshot']
export type AgentRow = components['schemas']['RailConversationOut']
export type Topic = components['schemas']['RailTopicOut']
export type ClosedTopic = components['schemas']['ThreadOut']
export type ChannelGroup = components['schemas']['ChatChannelRailAgentOut']
export type Channel = components['schemas']['ChatChannelRailChannelOut']

export const RAIL_RECENT_LIMIT = 20
export const CHATS_COLLAPSED_KEY = 'agnes.rail.chats.collapsed'

export type Indicator = 'running' | 'attention' | 'done' | 'error'

export interface RailSessions {
  pinned: SessionRow[]
  recent: SessionRow[]
  shown: number
}

export function railSessions(sessions: SessionRow[], agentsOn: boolean): RailSessions {
  const shown = sessions.filter(
    (s) =>
      s.message_count !== 0 &&
      s.agent_is_default !== false &&
      !(agentsOn && (s.agent_thread === 'main' || s.agent_thread === 'topic')),
  )
  return {
    pinned: shown.filter((s) => s.pinned),
    recent: shown.filter((s) => !s.pinned && !s.unattended),
    shown: shown.length,
  }
}

export function compareAt(a: string, b: string): number {
  const ta = Date.parse(a)
  const tb = Date.parse(b)
  if (!Number.isNaN(ta) && !Number.isNaN(tb)) return ta === tb ? 0 : ta < tb ? -1 : 1
  return a === b ? 0 : a < b ? -1 : 1
}

export function deriveIndicator(
  status: SessionStatus | null | undefined,
  seenAt: string | null | undefined,
): Indicator | null {
  if (!status?.state) return null
  if (status.state === 'running') return 'running'
  if (status.state === 'awaiting_approval' || status.state === 'awaiting_answer') return 'attention'
  if (status.state !== 'idle') return null
  const outcome = status.outcome
  if (!outcome || outcome === 'cancelled') return null
  const at = status.at ?? ''
  if (seenAt && compareAt(seenAt, at) >= 0) return null
  if (outcome === 'completed') return 'done'
  if (outcome === 'error' || outcome === 'budget') return 'error'
  return null
}

export interface NotifyCheck {
  enabled: boolean
  status: SessionStatus | null
  prev: SessionStatus | null
  currentChatId: string | null
  visible: boolean
  focused: boolean
}

export function shouldNotify({
  enabled,
  status,
  prev,
  currentChatId,
  visible,
  focused,
}: NotifyCheck): boolean {
  if (!enabled || !status?.state || !prev) return false
  if (currentChatId && status.chat_id === currentChatId && visible && focused) return false
  const state = status.state
  const prevState = prev.state || null
  if (state === prevState && (status.outcome ?? null) === (prev.outcome ?? null)) return false
  if (state === 'awaiting_approval' || state === 'awaiting_answer') return prevState !== state
  if (state === 'idle' && prevState === 'running') {
    return (
      status.outcome === 'completed' || status.outcome === 'error' || status.outcome === 'budget'
    )
  }
  return false
}

export function notificationCopy(status: SessionStatus, title: string, brand: string) {
  const name = title.trim() || 'Untitled chat'
  const brandName = brand.trim() || 'Agnes'
  if (status.state === 'awaiting_approval')
    return { title: `${brandName} needs your input`, body: `${name}: approve a tool call` }
  if (status.state === 'awaiting_answer')
    return { title: `${brandName} needs your input`, body: `${name}: answer a question` }
  if (status.outcome === 'error' || status.outcome === 'budget')
    return { title: 'Turn failed', body: name }
  return { title: 'Answer ready', body: name }
}

export function attentionCount(statuses: Iterable<SessionStatus>): number {
  let n = 0
  for (const status of statuses) if (deriveIndicator(status, null) === 'attention') n += 1
  return n
}

export function agentInitials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean)
  if (words.length === 0) return '?'
  const first = [...(words[0] ?? '')]
  const last = [...(words[words.length - 1] ?? '')]
  const letters = words.length === 1 ? first.slice(0, 2) : [first[0], last[0]]
  return letters.join('').toUpperCase()
}

export type AgentEntry =
  | { row: AgentRow; agentId: string; agentName: string }
  | { row: null; agentId: string; agentName: string }

export function agentEntries(rows: AgentRow[], groups: ChannelGroup[]): AgentEntry[] {
  const entries: AgentEntry[] = rows.map((row) => ({
    row,
    agentId: row.agent_id,
    agentName: row.agent_name,
  }))
  for (const group of groups) {
    if (group.runnable !== true || rows.some((row) => row.agent_id === group.agent_id)) continue
    entries.push({ row: null, agentId: group.agent_id, agentName: group.agent_name })
  }
  return entries
}

export function channelsFlat(groups: ChannelGroup[]) {
  const flat = groups.flatMap((group) => group.channels.map((channel) => ({ group, channel })))
  return flat.sort(
    (a, b) =>
      a.channel.name.localeCompare(b.channel.name, undefined, { sensitivity: 'base' }) ||
      (a.channel.id < b.channel.id ? -1 : 1),
  )
}

export const AGENT_CHANNEL_LINE = 'Your agents ask each other'

export function channelLabel(channel: Channel, agentName: string): string {
  if (channel.sealed) return `${channel.name}, history hidden`
  const parts = [channel.name]
  if (channel.agent_channel) parts.push(AGENT_CHANNEL_LINE)
  else if (agentName) parts.push(`with ${agentName}`)
  if (channel.blocked && !channel.agent_channel) parts.push('agent paused')
  if (channel.mentioned) parts.push('you were mentioned')
  else if (channel.unread > 0 && !channel.agent_channel) parts.push('unread messages')
  return parts.join(', ')
}

export function topicTitle(topic: { title?: string | null }): string {
  return topic.title || 'Untitled topic'
}

export function limitMessage(limit: unknown): string {
  return limit
    ? `You already have ${String(limit)} open topics with this agent. Mark one done to open another.`
    : 'You already have the most open topics allowed with this agent. Mark one done to open another.'
}

export function agentHref(agentId: string, sessionId?: string): string {
  const open = `/agents?open=${encodeURIComponent(agentId)}`
  return sessionId ? `${open}&session=${encodeURIComponent(sessionId)}` : open
}

export interface RailPlace {
  chatId: string | null
  channelId: string | null
  agentId: string | null
  agentSession: string | null
}

export function railPlaceOf(pathname: string, searchStr: string): RailPlace {
  const params = new URLSearchParams(searchStr)
  const path = pathname.replace(/\/$/, '')
  return {
    chatId: path === '/chat' ? params.get('session') : null,
    channelId: path === '/chat' ? params.get('channel') : null,
    agentId: path === '/agents' ? params.get('open') : null,
    agentSession: path === '/agents' ? params.get('session') : null,
  }
}

export type AgentMarkKind = 'named' | 'gone' | 'default'

export function agentMarkKind(s: SessionRow): AgentMarkKind | null {
  if (s.agent_unresolved) return null
  if (s.agent_deleted && s.agent_name) return 'gone'
  if (s.agent_is_default) return 'default'
  if (!s.agent_name) return null
  return 'named'
}

export function describeSession(s: SessionRow, conversation: string, brand: string): string {
  const kind = agentMarkKind(s)
  const who =
    kind === 'default'
      ? brand || 'Agnes'
      : kind === 'gone'
        ? `${s.agent_name ?? ''} · removed`
        : kind === 'named'
          ? (s.agent_name ?? '')
          : ''
  return who ? `${conversation} — ${who}` : conversation
}
