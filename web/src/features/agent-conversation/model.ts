import { shortDate, toDate } from '../../patterns'
import {
  agentStatusLabel,
  isRecipient,
  isUnpublished,
  rowStatus,
  type AgentIndexRow,
} from '../agents-list/model'
import { STATUS_WORDS, TASK_WAITING_END } from '../../patterns/statusWords'
import { nextRunWords } from '../agents-list/when'
import type { ScheduleRow } from '../agent-schedules/types'
import type { ScheduleHint } from '../agents-list/revealHints'
import type { ConversationArtifact } from '../chat/model'
import type { SavedEntry } from '../chat/useLibrarySaves'
import type { SessionFile } from './api'

export type PanelFileAction =
  | { action: 'preview' | 'save' | 'publish'; file: SessionFile }
  | { action: 'beside'; artifactId: string; shareId: string | null }

export interface PanelConversation {
  sessionId: string | null
  artifacts: readonly ConversationArtifact[]
  beside: boolean
  saves: readonly SavedEntry[]
}

export const PANEL_DOCK_QUERY = '(min-width: 1280px)'
export const PANEL_DOCK_QUERY_NEXT = '(min-width: 1440px)'
const PANEL_KEY = 'agnes.agent-conversation.panel'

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

export type PanelTab = 'runs' | 'files' | 'computer' | 'about'

export type PageSchedules = readonly ScheduleRow[] | ScheduleHint

export function scheduleHintOf(schedules: readonly ScheduleRow[]): ScheduleHint {
  return {
    next:
      schedules
        .filter((s) => s.enabled && s.next_run_at)
        .map((s) => s.next_run_at as string)
        .sort()[0] ?? null,
    waiting: schedules.some((s) => s.last_run?.end_reason === TASK_WAITING_END),
  }
}

const summary = (schedules: PageSchedules): ScheduleHint =>
  Array.isArray(schedules)
    ? scheduleHintOf(schedules as readonly ScheduleRow[])
    : (schedules as ScheduleHint)

export function waitingOnHandoff(agent: AgentIndexRow, schedules: PageSchedules): boolean {
  if (rowStatus(agent) || isUnpublished(agent)) return false
  return summary(schedules).waiting
}

export const withLiveWork = (agent: AgentIndexRow, working: boolean): AgentIndexRow =>
  working && !agent.running ? { ...agent, running: true } : agent

export function statusLine(
  agent: AgentIndexRow,
  schedules: PageSchedules,
  now: Date = new Date(),
  compact = false,
): string {
  if (isRecipient(agent)) {
    const owner = agent.ownership.owner_name || 'someone'
    return compact ? `Shared by ${owner}` : `Shared by ${owner} · works when you ask`
  }
  const draft = isUnpublished(agent) ? STATUS_WORDS.draft : null
  if (compact) return rowStatus(agent)?.label ?? draft ?? ''
  const word = waitingOnHandoff(agent, schedules)
    ? STATUS_WORDS.waiting
    : rowStatus(agent)
      ? agentStatusLabel(agent)
      : draft
  const next = summary(schedules).next
  const when = next ? nextRunWords(next, now) : ''
  return [word, when || null].filter(Boolean).join(' · ')
}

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
