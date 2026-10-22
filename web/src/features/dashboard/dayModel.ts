import { daysFrom, shortDate, toDate } from '../../patterns'
import type { ConnectionSource } from '../my-connections/api'
import { sourceSignIn } from '../my-connections/model'
import type { AgentIndexRow } from '../agents-list/model'
import type { AdminSignal, HomeSummary, InboxItem } from './api'
import { CALENDAR_SLUG, LINEAR_SLUG, agentDayRows, type DayAction } from './model'

export type DayKind = 'meeting' | 'task' | 'agent'
export type NeedKind = 'agent' | 'inbox' | 'signal'

export type DayState = 'not-offered' | 'not-connected' | 'expired' | 'loading' | 'error' | 'ready'

export type TaskStatus = 'todo' | 'in_progress' | 'blocked'

export interface DaySource {
  id: string
  name: string
  slug?: string | null
  hasIcon?: boolean
  connectHref?: string
}

interface DayItemBase {
  id: string
  title: string
  context?: string
  action: DayAction
  source: DaySource
}

export type DayItem =
  | (DayItemBase & { kind: 'meeting'; start: string; end?: string; join?: DayAction })
  | (DayItemBase & { kind: 'task'; status: TaskStatus; due?: string | null; project?: string })
  | (DayItemBase & { kind: 'agent'; at: string; agent: AgentIndexRow; urgent?: boolean })
  | (DayItemBase & { kind: 'inbox'; at: string; item: InboxItem })
  | (DayItemBase & { kind: 'signal'; at: string; signal: AdminSignal })

export interface DayGroup {
  kind: DayKind
  source: DaySource
  state: DayState
  items: DayItem[]
  error?: string
}

export const AGNES_SOURCE: DaySource = { id: 'agnes', name: 'Agnes' }

export function sourceOf(source: ConnectionSource, connectHref?: string): DaySource {
  return {
    id: source.id,
    name: source.display_name || source.name,
    slug: source.catalog_slug,
    hasIcon: source.has_icon,
    connectHref,
  }
}

const SOURCE_NAME: Record<'meeting' | 'task', string> = {
  meeting: 'Google Calendar',
  task: 'Linear',
}

export function connectionGroup(
  kind: 'meeting' | 'task',
  connections: ConnectionSource[] | null | undefined,
  hrefFor: (source: ConnectionSource) => string,
): DayGroup {
  const slug = kind === 'meeting' ? CALENDAR_SLUG : LINEAR_SLUG
  const absent: DaySource = { id: slug, name: SOURCE_NAME[kind], slug }
  if (connections === undefined) return { kind, source: absent, state: 'loading', items: [] }
  if (connections === null)
    return {
      kind,
      source: absent,
      state: 'error',
      items: [],
      error: `${SOURCE_NAME[kind]} could not be loaded.`,
    }
  const source = connections.find((s) => s.catalog_slug === slug && s.offered !== false)
  const signIn = source ? sourceSignIn(source) : null
  if (!source || signIn === null) return { kind, source: absent, state: 'not-offered', items: [] }
  const day = sourceOf(source, hrefFor(source))
  if (signIn === 'connected') return { kind, source: day, state: 'ready', items: [] }
  return { kind, source: day, state: signIn === 'expired' ? 'expired' : 'not-connected', items: [] }
}

export function agentGroup(summary: HomeSummary): DayGroup {
  const base = { kind: 'agent' as const, source: AGNES_SOURCE }
  if (summary.agents === undefined || summary.schedules === undefined)
    return { ...base, state: 'loading', items: [] }
  if (summary.agents === null)
    return { ...base, state: 'error', items: [], error: 'Your agents could not be loaded.' }
  return {
    ...base,
    state: 'ready',
    items: agentDayRows(summary).map((row) => ({
      kind: 'agent',
      id: row.key,
      at: row.at,
      agent: row.agent,
      title: row.title,
      context: row.sub,
      action: row.action,
      source: AGNES_SOURCE,
      urgent: row.agent.failed || row.action.label === 'Reconnect',
    })),
  }
}

const INBOX_ACTION: Record<string, string> = {
  admin_queue: 'Review',
  artifact_access_request: 'Review',
  artifact_code_review: 'Review',
  metric_owner: 'Review',
  decision_confirmation_requested: 'Decide',
  decision_request_routed: 'Decide',
  decision_request_draft: 'Finish',
  agent_share_declined: 'Open',
  template_share_declined: 'Open',
}

export function inboxActionLabel(kind: string): string {
  return INBOX_ACTION[kind] ?? 'Open'
}

export function inboxNeedItem(item: InboxItem): DayItem {
  return {
    kind: 'inbox',
    id: `inbox:${item.id}`,
    at: item.created_at,
    item,
    title: item.title,
    context: item.body?.trim() || item.reason,
    action: {
      label: inboxActionLabel(item.kind),
      href: `/inbox?item=${encodeURIComponent(item.id)}`,
    },
    source: AGNES_SOURCE,
  }
}

export function signalNeedItem(signal: AdminSignal): DayItem {
  return {
    kind: 'signal',
    id: `signal:${signal.key}`,
    at: '',
    signal,
    title: signal.failed ? `${signal.title}: couldn’t check` : signal.title,
    context: signal.blurb,
    action: { label: 'Fix', href: signal.href || '/admin' },
    source: AGNES_SOURCE,
  }
}

const urgency = (item: DayItem) =>
  item.kind === 'signal' ? 0 : item.kind === 'agent' && item.urgent ? 0 : 1

const timeOf = (item: DayItem) => ('at' in item && item.at ? Date.parse(item.at) || 0 : 0)

export interface NeedCounts {
  agent: number
  inbox: number
  signal: number
}

export function needsYouGroup(
  summary: HomeSummary,
): DayGroup & { counts: NeedCounts; agentsFailed?: boolean } {
  const agents = agentGroup(summary)
  const inbox = (summary.inbox ?? []).filter((item) => item.needs_you).map(inboxNeedItem)
  const signals = (summary.signals ?? []).filter((s) => s.failed || s.count > 0).map(signalNeedItem)
  const counts = { agent: agents.items.length, inbox: inbox.length, signal: signals.length }
  const others = [...signals, ...inbox]
  const inboxLoading = summary.inbox === undefined
  if (agents.state === 'loading' || (inboxLoading && agents.state === 'ready'))
    return others.length > 0 && !inboxLoading
      ? { ...agents, state: 'ready', items: others.sort(byNeed), counts }
      : { ...agents, state: 'loading', items: [], counts }
  if (agents.state === 'error')
    return { ...agents, state: 'ready', items: others.sort(byNeed), counts, agentsFailed: true }
  return { ...agents, items: [...agents.items, ...others].sort(byNeed), counts }
}

const byNeed = (a: DayItem, b: DayItem) => urgency(a) - urgency(b) || timeOf(b) - timeOf(a)

export function needsYouMore(
  counts: NeedCounts,
  shown: DayItem[],
): { label: string; href: string }[] {
  const left = (kind: NeedKind) => counts[kind] - shown.filter((item) => item.kind === kind).length
  return [
    { kind: 'agent' as const, where: 'on Agents', href: '/agents' },
    { kind: 'inbox' as const, where: 'in Inbox', href: '/inbox' },
    { kind: 'signal' as const, where: 'in Admin', href: '/admin' },
  ]
    .filter(({ kind }) => left(kind) > 0)
    .map(({ kind, where, href }) => ({ label: `${left(kind)} more ${where}`, href }))
}

export function dueLabel(due: string | null | undefined, now: Date = new Date()): string | null {
  const at = toDate(due)
  if (!at) return null
  const days = daysFrom(at, now)
  if (days < 0) return 'Overdue'
  if (days === 0) return 'Due today'
  if (days === 1) return 'Due tomorrow'
  return `Due ${shortDate(at, now)}`
}

export const JOIN_LEAD_MS = 10 * 60 * 1000

const MEETING_FALLBACK_MS = 30 * 60 * 1000

type Meeting = Extract<DayItem, { kind: 'meeting' }>

function meetingSpan(item: Meeting): { start: number; end: number } | null {
  const start = toDate(item.start)?.getTime()
  if (start === undefined) return null
  const end = toDate(item.end)?.getTime() ?? start + MEETING_FALLBACK_MS
  return { start, end }
}

export function canJoin(item: Meeting, now: Date = new Date()): boolean {
  const span = meetingSpan(item)
  if (!span || !item.join) return false
  const at = now.getTime()
  return at >= span.start - JOIN_LEAD_MS && at < span.end
}

export function upcomingItems(items: DayItem[], now: Date = new Date()): DayItem[] {
  return items.filter((item) => {
    if (item.kind !== 'meeting') return true
    const span = meetingSpan(item)
    return !span || span.end > now.getTime()
  })
}

export const MEETINGS_SHOWN = 4
export const TASKS_SHOWN = 5
export const NEEDS_SHOWN = 5

export const DAY_EMPTY: Record<DayKind, string> = {
  meeting: 'Nothing today.',
  task: 'Nothing today.',
  agent: 'Nothing needs you. Your agents are running fine.',
}

export interface EmptyCopy {
  title: string
  line: string
}

export const NEEDS_EMPTY: EmptyCopy = {
  title: 'Nothing needs you',
  line: 'Approvals, failed runs and requests waiting on you land here.',
}

export const TODAY_EMPTY: EmptyCopy = {
  title: 'Your day is clear',
  line: 'Today’s meetings and scheduled agent runs show up here.',
}

export const TODAY_NOTHING_ON: EmptyCopy = {
  title: 'Today shows nothing yet',
  line: 'Turn on meetings or agent runs in Customize.',
}

export const TASKS_EMPTY: EmptyCopy = {
  title: 'No open tasks',
  line: 'Linear issues assigned to you show up here.',
}

export const DAY_HEADING: Record<DayKind, string> = {
  meeting: 'Meetings',
  task: 'Tasks',
  agent: 'Agents',
}
