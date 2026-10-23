import { clock, daysFrom, keepAcronyms, relativeAgo, toDate } from '../../patterns'
import { needsAttention } from '../agent-schedules/attention'
import type { ScheduleRow } from '../agent-schedules/types'
import { agentStatusLabel, needsYou, type AgentIndexRow } from '../agents-list/model'
import type { AgentResult, HomeSummary, InboxItem } from './api'

export const DAY_ROWS_SHOWN = 4
export const AGENT_RESULTS_SHOWN = 4
const RESULT_WINDOW_MS = 7 * 24 * 60 * 60 * 1000

export function greeting(hour: number): string {
  if (hour >= 5 && hour < 12) return 'Good morning'
  if (hour >= 12 && hour < 18) return 'Good afternoon'
  return 'Good evening'
}

export function firstName(name: string | null | undefined): string | null {
  const first = (name ?? '').trim().split(/\s+/)[0]
  return first || null
}

const latest = (values: (string | null | undefined)[]) =>
  values.filter((v): v is string => !!v).sort((a, b) => Date.parse(b) - Date.parse(a))[0] ?? ''

export interface DayAction {
  label: string
  href: string
}

export interface AgentDayRow {
  key: string
  at: string
  agent: AgentIndexRow
  title: string
  sub: string
  action: DayAction
}

type Fix = NonNullable<NonNullable<ScheduleRow['attention_summary']>['fix']>

const SHORT_ACTIONS: Record<string, string> = {
  'Answer it': 'Answer',
  'Allow the tool it needed': 'Allow tool',
  'Open the conversation': 'Open',
  'Open the agent': 'Open',
  'Raise the run budget': 'Raise budget',
}

export function shortAction(fix: Pick<Fix, 'kind' | 'label'> | null | undefined): string {
  if (!fix) return 'Open'
  if (SHORT_ACTIONS[fix.label]) return SHORT_ACTIONS[fix.label]!
  if (/^reconnect/i.test(fix.label)) return 'Reconnect'
  if (/^connect/i.test(fix.label)) return 'Connect'
  if (fix.kind === 'retry') return 'Retry'
  return 'Open'
}

const TECHNICAL = /^([^:]{2,60}):\s*\d{3}\s[^.]*\.?\s*/

const sourceName = (raw: string) =>
  raw === raw.toLowerCase() ? raw[0]!.toUpperCase() + raw.slice(1) : raw

const consequence = (text: string) => {
  const match = /,?\s*so\s+(.+?)\.?$/i.exec(text)
  return match ? `, so ${match[1]}` : ''
}

export function humanRunMessage(code: string | null | undefined, message: string): string {
  const text = message.trim()
  const technical = TECHNICAL.exec(text)
  if (!technical) return text
  const source = sourceName(technical[1]!.trim())
  const rest = text.slice(technical[0].length)
  if (code === 'mcp_auth_failed' || /\b40[13]\b/.test(technical[0]))
    return `${source} sign-in expired${consequence(rest)}.`
  if (code === 'source_timeout' || /\b50[234]\b/.test(technical[0]))
    return `${source} didn’t answer in time${consequence(rest)}.`
  return rest ? rest[0]!.toUpperCase() + rest.slice(1) : text
}

function agentDayRow(agent: AgentIndexRow, schedules: ScheduleRow[]): AgentDayRow {
  const own = schedules.filter((s) => s.agent_id === agent.id && needsAttention(s))
  const withFix = own.find((s) => s.attention_summary?.fix?.href)
  const fix = withFix?.attention_summary?.fix
  const agentHref = `/agents?open=${encodeURIComponent(agent.id)}`
  const summary = (withFix ?? own[0])?.attention_summary
  const reconnect =
    summary?.last_error_code === 'mcp_auth_failed'
      ? own.flatMap((s) => s.connection_issues ?? [])[0]
      : undefined
  const message = summary?.last_message
    ? humanRunMessage(summary.last_error_code, summary.last_message)
    : undefined
  return {
    key: `agent:${agent.id}`,
    at: latest([...own.map((s) => s.attention_summary?.last_at), agent.updated_at]),
    agent,
    title: agent.name,
    sub: message?.trim() || agentStatusLabel(agent),
    action: reconnect
      ? { label: 'Reconnect', href: reconnect.href }
      : {
          label: fix?.href
            ? shortAction(fix)
            : agent.failed
              ? 'See why'
              : agent.stuck
                ? 'Check'
                : 'Open',
          href: own.length === 1 && fix?.href ? fix.href : agentHref,
        },
  }
}

export function agentDayRows(summary: HomeSummary): AgentDayRow[] {
  return (summary.agents ?? [])
    .filter(needsYou)
    .map((a) => agentDayRow(a, summary.schedules ?? []))
    .sort((a, b) => Date.parse(b.at || '0') - Date.parse(a.at || '0'))
}

export const CALENDAR_SLUG = 'google-calendar'
export const LINEAR_SLUG = 'linear'

export function agentResults(
  schedules: ScheduleRow[] | null | undefined,
  now: Date = new Date(),
): AgentResult[] {
  return (schedules ?? [])
    .flatMap((schedule) =>
      schedule.last_success?.finished_at ? [{ run: schedule.last_success, schedule }] : [],
    )
    .filter((r) => now.getTime() - Date.parse(r.run.finished_at!) < RESULT_WINDOW_MS)
    .sort((a, b) => Date.parse(b.run.finished_at!) - Date.parse(a.run.finished_at!))
}

export function reportHeadline(summary: string | null | undefined): string | null {
  const text = (summary ?? '').trim()
  if (!text) return null
  const match = /^.+?[.!?](?=\s+[A-Z0-9]|$)/s.exec(text)
  return (match ? match[0] : text).trim()
}

const MONEY_OR_PERCENT =
  /(?:[-−+]?[€$£]\s?\d[\d,.]*\s?[kKmM]?|[-−+]?\d[\d,.]*\s?(?:EUR|USD|GBP|CZK|%|[kKmM]\b))/
const ANY_NUMBER = /[-−+]?\d[\d,.]*/

export function keyFigure(headline: string | null): string | null {
  if (!headline) return null
  const figure = MONEY_OR_PERCENT.exec(headline) ?? ANY_NUMBER.exec(headline)
  return figure ? figure[0].trim().replace(/[.,]$/, '') : null
}

export type SuggestionTone = 'good' | 'info' | 'violet' | 'bad' | 'neutral'

export interface PersonalSuggestion {
  id: string
  label: string
  href?: string
  reason: string
  tone: SuggestionTone
  kind: 'number' | 'report' | 'task' | 'meeting' | 'agent'
}

export interface LastChat {
  id: string
  title?: string | null
  message_count?: number | null
  agent_thread?: string | null
  last_message_at?: string | null
  started_at?: string | null
  answered?: boolean | null
  status?: { state?: string | null; outcome?: string | null } | null
}

const unquote = (text: string) => text.replace(/[.!?]+$/, '').trim()

export function isResumableChat(chat: LastChat): boolean {
  return !!chat.title?.trim() && chat.message_count !== 0 && !chat.agent_thread
}

const questionKey = (text: string) =>
  text
    .toLowerCase()
    .replace(/[“”"'‘’…().,!?:]/g, '')
    .replace(/\s+/g, ' ')
    .trim()

export function sameQuestion(a: string, b: string): boolean {
  const x = questionKey(a)
  const y = questionKey(b)
  if (!x || !y) return false
  return x === y || (Math.min(x.length, y.length) >= 24 && (x.startsWith(y) || y.startsWith(x)))
}

export interface DaySignals {
  meetings?: DayMeeting[]
  tasks?: DayTask[]
  agents?: AgentIndexRow[] | null
  needs?: { title: string; action: DayAction }[]
  pending?: boolean
}

export interface DayMeeting {
  id: string
  title: string
  start: string
  end?: string
}

export interface DayTask {
  id: string
  title: string
  due?: string | null
  status?: string
}

const SOON_MS = 3 * 60 * 60 * 1000

const TASK_VERBS =
  /^(approve|send|write|reconcile|move|review|fix|finish|update|prepare|draft|check|close|sign|file|book|submit|create|set up|follow up on)\s+(the\s+)?/i

export function taskSubject(title: string): string {
  const plain = title.trim().replace(/[.!?]+$/, '')
  const match = TASK_VERBS.exec(plain)
  if (!match || match[0].length >= plain.length) return `“${plain}”`
  return `the ${plain.slice(match[0].length)}`
}

function taskQuestion(tasks: DayTask[], now: Date): PersonalSuggestion | null {
  const overdue = tasks
    .filter((task) => {
      const due = toDate(task.due)
      return !!due && daysFrom(due, now) < 0
    })
    .sort((a, b) => Date.parse(a.due!) - Date.parse(b.due!))[0]
  if (!overdue) return null
  return {
    id: `task:${overdue.id}`,
    kind: 'task',
    label: `What’s blocking ${taskSubject(overdue.title)}?`,
    reason: 'Overdue task',
    tone: 'bad',
  }
}

const MEETING_WORD =
  /\b(meeting|call|sync|review|standup|stand-up|1:1|one-on-one|interview|demo|kickoff|kick-off|retro|check-in|workshop|briefing|catch-up|offsite|all-hands|townhall|town hall|planning|session)\b/i

export const briefLabel = (title: string) =>
  MEETING_WORD.test(title) ? `Brief me for the ${title}` : `Brief me for the ${title} meeting`

function meetingQuestion(meetings: DayMeeting[], now: Date): PersonalSuggestion | null {
  const at = now.getTime()
  const next = meetings
    .filter((m) => {
      const start = toDate(m.start)?.getTime()
      return start !== undefined && start > at && start - at <= SOON_MS
    })
    .sort((a, b) => Date.parse(a.start) - Date.parse(b.start))[0]
  if (!next) return null
  return {
    id: `meeting:${next.id}`,
    kind: 'meeting',
    label: briefLabel(keepAcronyms(next.title.trim())),
    reason: `Meeting at ${clock(toDate(next.start)!)}`,
    tone: 'info',
  }
}

function agentQuestion(
  agents: AgentIndexRow[],
  needs: { title: string; action: DayAction }[],
): PersonalSuggestion | null {
  const oneClick = new Set(needs.filter((n) => n.action.label === 'See why').map((n) => n.title))
  const agent = agents.find((a) => a.failed && !oneClick.has(keepAcronyms(a.name)))
  if (!agent) return null
  return {
    id: `agent:${agent.id}`,
    kind: 'agent',
    label: `Why did ${keepAcronyms(agent.name)} fail?`,
    reason: 'Agent run failed',
    tone: 'bad',
  }
}

function reportQuestion(results: AgentResult[]): PersonalSuggestion | null {
  const report = results[0]
  if (!report) return null
  const headline = reportHeadline(report.run.summary)
  const name = report.schedule.name
  const finding = headline ? unquote(withoutFigure(headline, keyFigure(headline))) : null
  return {
    id: `report:${report.run.id}`,
    kind: 'report',
    label: finding
      ? `What’s behind “${finding}” in the ${name} report?`
      : `What did the latest ${name} report find?`,
    reason: `From ${name}`,
    tone: 'good',
  }
}

export function personalSuggestions({
  results,
  chats = [],
  day = {},
  now = new Date(),
}: {
  results: AgentResult[]
  chats?: LastChat[]
  day?: DaySignals
  now?: Date
}): PersonalSuggestion[] {
  const recent = chats.filter(isResumableChat)
  const asked = (label: string) => recent.some((chat) => sameQuestion(chat.title!, label))
  const candidates = [
    taskQuestion(day.tasks ?? [], now),
    meetingQuestion(day.meetings ?? [], now),
    agentQuestion(day.agents ?? [], day.needs ?? []),
    reportQuestion(results),
  ]
  return candidates.filter((c): c is PersonalSuggestion => !!c && !asked(c.label))
}

function seeded(text: string): number {
  let hash = 2166136261
  for (let i = 0; i < text.length; i++) hash = Math.imul(hash ^ text.charCodeAt(i), 16777619)
  return hash >>> 0
}

export function dayOrder<T extends { id: string }>(items: T[], now = new Date()): T[] {
  const day = `${now.getFullYear()}-${now.getMonth() + 1}-${now.getDate()}`
  return [...items].sort((a, b) => seeded(`${day}:${a.id}`) - seeded(`${day}:${b.id}`))
}

export const NEEDS_ID = 'home-needs-you'
export const TODAY_ID = 'home-today'
export const TASKS_ID = 'home-tasks'
export type TodayState = 'done' | 'failed' | 'running' | 'next' | 'needs-you'

export interface TodayRun {
  key: string
  at: string
  title: string
  sub: string
  state: TodayState
  href: string
}

const sameDay = (value: string | null | undefined, now: Date) => {
  const at = toDate(value)
  return !!at && daysFrom(at, now) === 0
}

const FAILED_RUN = new Set(['failed', 'error', 'timeout', 'cancelled'])
const WAITING_RUN = new Set(['needs_input', 'needs_attention'])

function todayRun(schedule: ScheduleRow, now: Date): TodayRun | null {
  const run = schedule.last_run
  const href = run
    ? `/agents?open=${encodeURIComponent(schedule.agent_id)}&run=${encodeURIComponent(run.id)}`
    : `/agents?open=${encodeURIComponent(schedule.agent_id)}`
  const base = { key: `run:${schedule.id}`, title: keepAcronyms(schedule.name), href }
  if (run && (run.status === 'running' || run.status === 'queued') && sameDay(run.started_at, now))
    return { ...base, at: run.started_at!, state: 'running', sub: 'Working on it now' }
  if (run?.finished_at && sameDay(run.finished_at, now)) {
    if (FAILED_RUN.has(run.status))
      return {
        ...base,
        at: run.finished_at,
        state: 'failed',
        sub: run.error_message
          ? humanRunMessage(run.error_code, run.error_message)
          : 'The run didn’t finish',
      }
    if (WAITING_RUN.has(run.status))
      return {
        ...base,
        at: run.finished_at,
        state: 'needs-you',
        sub: schedule.attention_summary?.last_message ?? reportHeadline(run.summary) ?? '',
      }
    return {
      ...base,
      at: run.finished_at,
      state: 'done',
      sub: reportHeadline(run.summary) ?? 'Finished',
    }
  }
  if (
    schedule.enabled !== false &&
    sameDay(schedule.next_run_at, now) &&
    Date.parse(schedule.next_run_at!) >= now.getTime()
  )
    return {
      ...base,
      href: `/agents?open=${encodeURIComponent(schedule.agent_id)}`,
      at: schedule.next_run_at!,
      state: 'next',
      sub: schedule.schedule_label ?? '',
    }
  return null
}

export function todayRuns(
  schedules: ScheduleRow[] | null | undefined,
  now: Date = new Date(),
): TodayRun[] {
  return (schedules ?? [])
    .map((s) => todayRun(s, now))
    .filter((r): r is TodayRun => r !== null)
    .sort((a, b) => Date.parse(a.at) - Date.parse(b.at))
}

export const WORK_DONE =
  /^\s*(checked|scanned|processed|reviewed|looked at|went through|analy[sz]ed)\b/i

export function withoutFigure(headline: string, figure: string | null): string {
  if (!figure) return headline
  const escaped = figure.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  return headline
    .replace(new RegExp(`\\s*\\(${escaped}\\)`), '')
    .replace(/\s+([.,!?])/g, '$1')
    .trim()
}

export interface RecentArtifact {
  id: string
  title?: string | null
  updated_at?: string | null
  created_by_agent_name?: string | null
  cover_source?: string | null
  cover_url?: string | null
}

export interface RecentArtifactCard {
  key: string
  title: string
  href: string
  seed: string
  cover: string | null
  meta: string
}

export const PICKUP_SHOWN = 4

const ownCover = (artifact: RecentArtifact) =>
  artifact.cover_url &&
  (artifact.cover_source === 'author' || artifact.cover_source === 'extracted')
    ? artifact.cover_url
    : null

export function recentArtifacts(
  artifacts: RecentArtifact[],
  now: Date = new Date(),
): RecentArtifactCard[] {
  return artifacts
    .filter((a) => a.title?.trim())
    .sort((a, b) => (Date.parse(b.updated_at ?? '') || 0) - (Date.parse(a.updated_at ?? '') || 0))
    .slice(0, PICKUP_SHOWN)
    .map((a) => ({
      key: a.id,
      title: a.title!.trim(),
      href: `/artifacts/${encodeURIComponent(a.id)}`,
      seed: a.id,
      cover: ownCover(a),
      meta: [a.created_by_agent_name?.trim() || 'You', relativeAgo(a.updated_at, now)]
        .filter(Boolean)
        .join(' · '),
    }))
}

export function seesNoData({
  summary,
  tables,
  needs,
  updates,
}: {
  summary: HomeSummary
  tables: { source_type?: string | null }[] | undefined
  needs: number | undefined
  updates: number | undefined
}): boolean {
  if (!tables || !summary.schedules || !summary.agents) return false
  if (needs !== 0 || updates !== 0) return false
  if (agentResults(summary.schedules).length > 0) return false
  if (agentDayRows(summary).length > 0) return false
  return tables.every((t) => t.source_type === 'internal')
}

export const NEW_SHOWN = 5

export interface NewItem {
  key: string
  item: InboxItem
  title: string
  sub: string
  at: string
  href: string
}

export function newForYou(
  updates: InboxItem[],
  unreadTotal?: number,
): { shown: NewItem[]; more: number; total: number } {
  const unread = updates
    .filter((item) => !item.read_at && !item.needs_you)
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
  return {
    shown: unread.slice(0, NEW_SHOWN).map((item) => ({
      key: item.id,
      item,
      title: keepAcronyms(item.title),
      sub: item.body?.trim() || item.reason,
      at: item.created_at,
      href: `/inbox?tab=updates&item=${encodeURIComponent(item.id)}`,
    })),
    more: Math.max(0, (unreadTotal ?? unread.length) - Math.min(unread.length, NEW_SHOWN)),
    total: Math.max(unreadTotal ?? 0, unread.length),
  }
}
