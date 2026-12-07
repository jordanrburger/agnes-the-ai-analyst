import { daysFrom, keepAcronyms, shortDate, toDate } from '../../patterns'
import type { ChatAbout } from '../../patterns/askHandoff'
import type { ConnectionSource } from '../my-connections/api'
import { sourceSignIn } from '../my-connections/model'
import type { AgentIndexRow } from '../agents-list/model'
import type { AdminSignal, DayFeed, HomeSummary, InboxItem, Loaded } from './api'
import { CALENDAR_SLUG, LINEAR_SLUG, agentDayRows, type DayAction } from './model'
import { currentBrand } from '../../brand'

export type DayKind = 'meeting' | 'task' | 'agent'
export type NeedKind = 'agent' | 'inbox' | 'signal'

export type DayState = 'not-offered' | 'not-connected' | 'expired' | 'loading' | 'error' | 'ready'

export type TaskStatus = 'todo' | 'in_progress' | 'blocked'

export type TaskStage = 'backlog' | 'triage' | 'todo' | 'in_progress' | 'in_review' | 'blocked'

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
  | (DayItemBase & {
      kind: 'meeting'
      start: string
      end?: string
      allDay?: boolean
      join?: DayAction
      about?: Extract<ChatAbout, { kind: 'meeting' }>
    })
  | (DayItemBase & {
      kind: 'task'
      status: TaskStatus
      stage: TaskStage
      stageName?: string
      priority?: number
      updatedAt?: string
      key?: string
      due?: string | null
      project?: string
      about?: Extract<ChatAbout, { kind: 'issue' }>
      mentions?: MeetingTime[]
    })
  | (DayItemBase & {
      kind: 'agent'
      at: string
      agent: AgentIndexRow
      urgent?: boolean
      adminFix?: boolean
    })
  | (DayItemBase & { kind: 'inbox'; at: string; item: InboxItem })
  | (DayItemBase & { kind: 'signal'; at: string; signal: AdminSignal })

export interface MeetingTime {
  start: string
  end?: string
}

export interface DayGroup {
  kind: DayKind
  source: DaySource
  state: DayState
  items: DayItem[]
  error?: string
  unreadable?: boolean
  more?: string
  backlog?: number
}

export const AGNES_SOURCE: DaySource = {
  id: 'agnes',
  get name() {
    return currentBrand().full
  },
}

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
      error: `${SOURCE_NAME[kind]} couldn’t be loaded.`,
    }
  const source = connections.find((s) => s.catalog_slug === slug && s.offered !== false)
  const signIn = source ? sourceSignIn(source) : null
  if (!source || signIn === null) return { kind, source: absent, state: 'not-offered', items: [] }
  const day = sourceOf(source, hrefFor(source))
  if (signIn === 'connected') return { kind, source: day, state: 'ready', items: [] }
  return { kind, source: day, state: signIn === 'expired' ? 'expired' : 'not-connected', items: [] }
}

export const isExternal = (href: string) => /^https?:\/\//.test(href)

type FeedItem = DayFeed['items'][number]

const PLAIN_DATE = /^(\d{4})-(\d{2})-(\d{2})$/

export function localDate(value: string | null | undefined): string | null | undefined {
  const parts = value ? PLAIN_DATE.exec(value) : null
  if (!parts) return value
  return new Date(Number(parts[1]), Number(parts[2]) - 1, Number(parts[3])).toISOString()
}

const some = <T>(value: T | null | undefined): T | undefined => value ?? undefined

const someList = (value: string[] | null | undefined) =>
  value && value.length > 0 ? value : undefined

function feedItem(
  kind: 'meeting' | 'task',
  row: FeedItem,
  source: DaySource,
  more: string,
): DayItem {
  const base = {
    id: `${kind}:${row.id}`,
    title: keepAcronyms(row.title),
    context: row.context ?? undefined,
    action: { label: 'Open', href: row.url ?? more },
    source,
  }
  const url = some(row.url)
  const description = some(row.description)
  if (kind === 'task')
    return {
      ...base,
      kind,
      context: undefined,
      status: row.status ?? 'todo',
      stage: row.stage ?? (row.status === 'in_progress' ? 'in_progress' : (row.status ?? 'todo')),
      stageName: some(row.status_name),
      priority: some(row.priority),
      updatedAt: some(row.updated_at),
      key: some(row.context),
      due: localDate(row.due),
      project: some(row.project),
      about: {
        kind: 'issue',
        key: some(row.context),
        title: row.title,
        status: some(row.status_name),
        due: some(row.due),
        project: some(row.project),
        labels: someList(row.labels),
        description,
        url,
      },
    }
  return {
    ...base,
    kind,
    start: row.start ?? '',
    end: row.end ?? undefined,
    allDay: row.all_day ?? false,
    join: row.join_url ? { label: 'Join', href: row.join_url } : undefined,
    about: {
      kind: 'meeting',
      title: row.title,
      start: some(row.start),
      end: some(row.end),
      all_day: row.all_day || undefined,
      organizer: some(row.organizer),
      location: some(row.location),
      attendees: someList(row.attendees),
      description,
      url,
      join_url: some(row.join_url),
    },
  }
}

export const RETRIES_BEFORE_ADMIN = 2

export function withFeed(group: DayGroup, feed: Loaded<DayFeed>, retries = 0): DayGroup {
  if (group.state !== 'ready' || group.kind === 'agent') return group
  const kind = group.kind
  if (feed === undefined) return { ...group, state: 'loading' }
  const more = feed?.more_url ?? undefined
  if (feed === null || feed.state === 'error')
    return {
      ...group,
      state: 'error',
      more,
      error:
        retries >= RETRIES_BEFORE_ADMIN
          ? `${group.source.name} still can’t be read. If it keeps failing, tell your admin.`
          : (feed?.message ?? `${group.source.name} couldn’t be read right now.`),
    }
  if (feed.state === 'expired') return { ...group, state: 'expired' }
  if (feed.state === 'not_connected') return { ...group, state: 'not-connected' }
  if (feed.state === 'unavailable') return { ...group, unreadable: true, more }
  return {
    ...group,
    more,
    backlog: feed.backlog_count ?? undefined,
    items: feed.items.map((row) => feedItem(kind, row, group.source, more ?? '')),
  }
}

const MENTION_MIN = 12

const words = (text: string) => new Set(text.toUpperCase().split(/[^A-Z0-9-]+/))

const mentionIn = (task: Extract<DayItem, { kind: 'task' }>, text: string) => {
  const key = task.about?.key?.toUpperCase()
  if (key && words(text).has(key)) return true
  const title = task.title.trim().toLowerCase()
  return title.length >= MENTION_MIN && title.includes(' ') && text.toLowerCase().includes(title)
}

export function withMentions(tasks: DayGroup, meetings: DayGroup | undefined): DayGroup {
  if (tasks.state !== 'ready' || meetings?.state !== 'ready') return tasks
  const timed = meetings.items.flatMap((item) =>
    item.kind === 'meeting' && !item.allDay
      ? [
          {
            at: { start: item.start, end: item.end },
            text: `${item.title}\n${item.about?.description ?? ''}`,
          },
        ]
      : [],
  )
  if (timed.length === 0) return tasks
  return {
    ...tasks,
    items: tasks.items.map((item) => {
      if (item.kind !== 'task') return item
      const mentions = timed.filter((m) => mentionIn(item, m.text)).map((m) => m.at)
      return mentions.length > 0 ? { ...item, mentions } : item
    }),
  }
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
      title: keepAcronyms(row.title),
      context: row.sub,
      action: row.action,
      source: AGNES_SOURCE,
      urgent: row.agent.failed || row.action.label === 'Reconnect',
      adminFix: row.adminFix,
    })),
  }
}

const INBOX_ACTION: Record<string, string> = {
  admin_queue: 'Review',
  artifact_access_request: 'Review',
  artifact_ownership_offer: 'Decide',
  connection_access_request: 'Review',
  artifact_code_review: 'Review',
  metric_owner: 'Review',
  memory_curator: 'Review',
  knowledge_report: 'Review',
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
    title: keepAcronyms(item.title),
    context: item.body?.trim() || undefined,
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
    title: keepAcronyms(signal.failed ? `${signal.title}: couldn’t check` : signal.title),
    context: signal.blurb,
    action: { label: 'Review', href: signal.href || '/admin' },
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

export const isUpkeep = (item: DayItem) =>
  item.kind === 'signal' || (item.kind === 'inbox' && !!item.item.upkeep)

export function needsYouGroup(
  summary: HomeSummary,
): DayGroup & { counts: NeedCounts; agentsFailed?: boolean } {
  const agents = agentGroup(summary)
  const inbox = (summary.inbox ?? []).filter((item) => item.needs_you).map(inboxNeedItem)
  const signals = (summary.signals ?? []).filter((s) => s.failed || s.count > 0).map(signalNeedItem)
  const counts = {
    agent: agents.items.length,
    inbox: inbox.filter((item) => !isUpkeep(item)).length,
    signal: signals.length,
  }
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

export const NEEDS_SHOWN = 5

export function needsYouMore(
  counts: NeedCounts,
  shown: DayItem[],
  inboxTotal = counts.inbox,
): { label: string; href: string }[] {
  const unloaded = Math.max(0, inboxTotal - counts.inbox)
  const left = (kind: NeedKind) =>
    counts[kind] -
    shown.filter((item) => item.kind === kind).length +
    (kind === 'inbox' ? unloaded : 0)
  return [
    { kind: 'agent' as const, where: 'on Agents', href: '/agents' },
    { kind: 'inbox' as const, where: 'in Inbox', href: '/inbox' },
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

export const DAY_EMPTY: Record<DayKind, string> = {
  meeting: 'No more meetings today.',
  task: 'No open issues assigned to you.',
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

export const DAY_HEADING: Record<DayKind, string> = {
  meeting: 'Meetings',
  task: 'Tasks',
  agent: 'Agents',
}

export const dayItemText = (item: DayItem): string[] => [
  item.title,
  item.context ?? '',
  item.kind === 'task' ? (item.key ?? '') : '',
]
