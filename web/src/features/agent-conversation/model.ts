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
import type { ConversationArtifact } from '../chat/model'
import type { SavedEntry } from '../chat/useLibrarySaves'
import type { SessionFile } from './api'

export const PANEL_MESSAGE = 'agnes:agent-panel'
export const PANEL_STATE_MESSAGE = 'agnes:agent-panel-state'
export const PANEL_READY_MESSAGE = 'agnes:agent-panel-ready'
export const PANEL_FOCUS_MESSAGE = 'agnes:agent-panel-focus'
export const AGENT_CONTEXT_MESSAGE = 'agnes:agent-context'
export const SESSION_MESSAGE = 'agnes:agent-conversation-session'
export const SAVE_TEMPLATE_MESSAGE = 'agnes:agent-save-template'
export const SHARE_MESSAGE = 'agnes:agent-share'
export const DUPLICATE_MESSAGE = 'agnes:agent-duplicate'
export const DELETE_MESSAGE = 'agnes:agent-delete'
export const LOOK_MESSAGE = 'agnes:agent-look'
export const SCHEDULES_CHANGED_MESSAGE = 'agnes:agent-schedules-changed'
export const AGENT_CREATED_MESSAGE = 'agnes:agent-created'
export const AGENT_DELETED_MESSAGE = 'agnes:agent-deleted'
export const HEADER_SHOWN_MESSAGE = 'agnes:agent-header-shown'
export const ARTIFACTS_MESSAGE = 'agnes:agent-conversation-artifacts'
export const FILE_ACTION_MESSAGE = 'agnes:agent-conversation-file-action'
export const CONNECTION_PICK_MESSAGE = 'agnes:agent-connection-pick'
export const CONNECTIONS_CHANGED_MESSAGE = 'agnes:agent-connections-changed'
export const CONNECTION_AVAILABLE_MESSAGE = 'agnes:agent-connection-available'

export type PanelFileAction =
  | { action: 'preview' | 'save' | 'publish'; file: SessionFile }
  | { action: 'beside'; artifactId: string; shareId: string | null }

export interface PanelConversation {
  sessionId: string | null
  artifacts: readonly ConversationArtifact[]
  beside: boolean
  saves: readonly SavedEntry[]
}

const isSavedEntry = (value: unknown): value is SavedEntry => {
  if (typeof value !== 'object' || value === null) return false
  const state: unknown = Reflect.get(value, 'state')
  if (typeof state !== 'object' || state === null) return false
  const status = Reflect.get(state, 'status')
  return (
    typeof Reflect.get(value, 'path') === 'string' &&
    typeof Reflect.get(value, 'stamp') === 'string' &&
    (status === 'saving' || (status === 'saved' && typeof Reflect.get(state, 'url') === 'string'))
  )
}

const isArtifactRow = (value: unknown): value is ConversationArtifact =>
  typeof value === 'object' &&
  value !== null &&
  typeof Reflect.get(value, 'artifact_id') === 'string' &&
  Array.isArray(Reflect.get(value, 'roles'))

export const panelConversationOf = (message: Record<string, unknown>): PanelConversation => ({
  sessionId: typeof message.sessionId === 'string' ? message.sessionId : null,
  artifacts: Array.isArray(message.artifacts) ? message.artifacts.filter(isArtifactRow) : [],
  beside: message.beside === true,
  saves: Array.isArray(message.saves) ? message.saves.filter(isSavedEntry) : [],
})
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

export type PanelTab = 'runs' | 'files' | 'computer' | 'about' | 'handoffs'

function nextRunAt(schedules: readonly ScheduleRow[]): string | null {
  return (
    schedules
      .filter((s) => s.enabled && s.next_run_at)
      .map((s) => s.next_run_at as string)
      .sort()[0] ?? null
  )
}

export function waitingOnHandoff(agent: AgentIndexRow, schedules: readonly ScheduleRow[]): boolean {
  if (rowStatus(agent) || isUnpublished(agent)) return false
  return schedules.some((s) => s.last_run?.end_reason === TASK_WAITING_END)
}

export const withLiveWork = (agent: AgentIndexRow, working: boolean): AgentIndexRow =>
  working && !agent.running ? { ...agent, running: true } : agent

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
  const word = waitingOnHandoff(agent, schedules)
    ? STATUS_WORDS.waiting
    : rowStatus(agent)
      ? agentStatusLabel(agent)
      : draft
  const next = nextRunAt(schedules)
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

export function tellParent(message: Record<string, unknown>) {
  if (window.parent === window) return
  try {
    window.parent.postMessage(message, window.location.origin)
  } catch {
    return
  }
}

export const SHOW_RUN_MESSAGE = 'agnes:show-run'
export const RUN_DETAILS_MESSAGE = 'agnes:run-details'
