import { shortDate, toDate } from '../../patterns'
import type { AgentRun } from '../agents-list/api'
import {
  agentStatusLabel,
  isRecipient,
  isUnpublished,
  rowStatus,
  type AgentIndexRow,
} from '../agents-list/model'
import { STATUS_WORDS } from '../../patterns/statusWords'
import { nextRunWords } from '../agents-list/when'
import type { ScheduleRow } from '../agent-schedules/types'

export const CONVERSATION_EVENT = 'agnes:agent-conversation'
export const OPEN_SESSION_EVENT = 'agnes:open-session'
export const OPEN_AGENT_EVENT = 'agnes:open-agent-conversation'
export const PREFETCH_MESSAGE = 'agnes:prefetch'
export const PREFETCH_HOVER_MS = 80
export const OPEN_TOPIC_EVENT = 'agnes:open-topic'
export const TOPIC_ACTION_EVENT = 'agnes:topic-action'

export const PANEL_MESSAGE = 'agnes:agent-panel'
export const PANEL_STATE_MESSAGE = 'agnes:agent-panel-state'
export const PANEL_READY_MESSAGE = 'agnes:agent-panel-ready'
export const PANEL_FOCUS_MESSAGE = 'agnes:agent-panel-focus'
export const AGENT_CONTEXT_MESSAGE = 'agnes:agent-context'
export const LIST_SHOWN_MESSAGE = 'agnes:agent-list-shown'
export const SESSION_MESSAGE = 'agnes:agent-conversation-session'
export const SAVE_TEMPLATE_MESSAGE = 'agnes:agent-save-template'
export const SHARE_MESSAGE = 'agnes:agent-share'
export const DUPLICATE_MESSAGE = 'agnes:agent-duplicate'
export const DELETE_MESSAGE = 'agnes:agent-delete'
export const LOOK_MESSAGE = 'agnes:agent-look'
export const SCHEDULES_CHANGED_MESSAGE = 'agnes:agent-schedules-changed'
export const HEADER_SHOWN_MESSAGE = 'agnes:agent-header-shown'
export const PANEL_DOCK_QUERY = '(min-width: 1280px)'
export const PANEL_DOCK_QUERY_NEXT = '(min-width: 1440px)'
const PANEL_KEY = 'agnes.agent-conversation.panel'

export interface ConversationDetail {
  agentId: string
  agentSlug: string | null
  sessionId: string | null
  readOnly: boolean
  liveSessionId: string | null
  topic: { title: string; closed: boolean } | null
}

export interface TopicItem {
  session_id: string
  kind: string
  title: string | null
  unread: boolean
  closed_at: string | null
  message_count: number
}

export interface ConversationListItem {
  id: string
  title: string | null
  started_at: string | null
  last_message_at: string | null
  message_count: number
  archived: boolean
  live: boolean
}

export interface ConversationList {
  live_session_id: string | null
  items: ConversationListItem[]
}

export type PanelTab = 'runs' | 'files' | 'about'

const str = (v: unknown) => (typeof v === 'string' && v ? v : null)

function asTopic(raw: unknown): ConversationDetail['topic'] {
  if (typeof raw !== 'object' || raw === null) return null
  const t = raw as Record<string, unknown>
  return { title: str(t.title) ?? 'Untitled topic', closed: t.closed === true }
}

export function asConversationDetail(detail: unknown): ConversationDetail | null {
  if (typeof detail !== 'object' || detail === null) return null
  const d = detail as Record<string, unknown>
  const agentId = str(d.agentId)
  if (!agentId) return null
  return {
    agentId,
    agentSlug: str(d.agentSlug),
    sessionId: str(d.sessionId),
    readOnly: d.readOnly === true,
    liveSessionId: str(d.liveSessionId),
    topic: asTopic(d.topic),
  }
}

export function nextRunAt(schedules: readonly ScheduleRow[]): string | null {
  return (
    schedules
      .filter((s) => s.enabled && s.next_run_at)
      .map((s) => s.next_run_at as string)
      .sort()[0] ?? null
  )
}

export function statusLine(
  agent: AgentIndexRow,
  schedules: readonly ScheduleRow[],
  now: Date = new Date(),
  compact = false,
): string {
  if (isRecipient(agent)) {
    const owner = agent.ownership.owner_name || 'someone'
    return compact ? `Shared by ${owner}` : `Shared by ${owner} · works when you ask`
  }
  const draft = isUnpublished(agent) ? STATUS_WORDS.draft : null
  if (compact) return rowStatus(agent)?.label ?? draft ?? ''
  const word = rowStatus(agent) ? agentStatusLabel(agent) : draft
  const next = nextRunAt(schedules)
  const when = next ? nextRunWords(next, now) : ''
  return [word, when || null].filter(Boolean).join(' · ')
}

export const isLiveRun = (r: Pick<AgentRun, 'status'>) =>
  r.status === 'running' || r.status === 'queued'

export function historyLabel(item: ConversationListItem): string {
  if (item.live) return 'Current'
  const started = toDate(item.started_at)
  const when = started ? shortDate(started) : ''
  return [when, item.title].filter(Boolean).join(' · ') || 'Earlier conversation'
}

export function readPanelChoice(): boolean | null {
  try {
    const v = window.localStorage.getItem(PANEL_KEY)
    return v === 'open' ? true : v === 'closed' ? false : null
  } catch {
    return null
  }
}

export function rememberPanelChoice(open: boolean) {
  try {
    window.localStorage.setItem(PANEL_KEY, open ? 'open' : 'closed')
  } catch {
    return
  }
}

export function tellParent(message: Record<string, unknown>) {
  if (window.parent === window) return
  try {
    window.parent.postMessage(message, window.location.origin)
  } catch {
    return
  }
}

export function openSession(sessionId: string, agentId?: string, archived?: boolean) {
  window.dispatchEvent(
    new CustomEvent(OPEN_SESSION_EVENT, { detail: { sessionId, agentId, archived } }),
  )
}

export function openTopic(agentId: string, topic: TopicItem) {
  window.dispatchEvent(
    new CustomEvent(OPEN_TOPIC_EVENT, {
      detail: {
        sessionId: topic.session_id,
        agentId,
        title: topic.title,
        messageCount: topic.message_count,
      },
    }),
  )
}

export function topicAction(action: 'close' | 'reopen' | 'rename') {
  window.dispatchEvent(new CustomEvent(TOPIC_ACTION_EVENT, { detail: { action } }))
}

export function topicsEnabled(): boolean {
  return document.body.dataset.agentTopics === '1'
}

export function openLive(agentId: string) {
  window.dispatchEvent(new CustomEvent(OPEN_AGENT_EVENT, { detail: { agentRef: agentId } }))
}

export const SHOW_RUN_MESSAGE = 'agnes:show-run'
export const RUN_DETAILS_MESSAGE = 'agnes:run-details'
