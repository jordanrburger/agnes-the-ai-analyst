import { clock, daysFrom, keepAcronyms, relativeAgo, toDate } from '../../patterns'
import type { ChatAbout } from '../../patterns/askHandoff'
import { needsAttention, scheduleFails } from '../agent-schedules/attention'
import type { ScheduleRow } from '../agent-schedules/types'
import { agentStatusLabel, needsYou, type AgentIndexRow } from '../agents-list/model'
import type { AgentResult, HomePin, HomeSummary, InboxItem } from './api'
import { changeOf, tileLabel, tileView } from './tileView'
import type { MetricChange } from '../../patterns/MetricTile'
import { formatNumber } from '../../patterns/numberFormat'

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
  adminFix?: boolean
}

type Fix = NonNullable<NonNullable<ScheduleRow['attention_summary']>['fix']>

const SHORT_ACTIONS: Record<string, string> = {
  Answer: 'Answer',
  'Open conversation': 'Open',
  'Open agent': 'Open',
}

export function shortAction(fix: Pick<Fix, 'kind' | 'label'> | null | undefined): string {
  if (!fix) return 'Open'
  if (SHORT_ACTIONS[fix.label]) return SHORT_ACTIONS[fix.label]!
  if (/^allow /i.test(fix.label)) return 'Allow tool'
  if (/^raise budget/i.test(fix.label)) return 'Raise budget'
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

const runReason = (s: ScheduleRow) => {
  const summary = s.attention_summary
  if (!summary?.last_message) return ''
  return humanRunMessage(summary.last_error_code, summary.last_message).trim().replace(/\.$/, '')
}

function severalSchedules(own: ScheduleRow[]): string {
  const head = `${own.length} schedules ${own.every(scheduleFails) ? 'failed' : 'need you'}`
  const reasons = new Set(own.map(runReason))
  const [reason] = reasons
  return reasons.size === 1 && reason ? `${head} · ${reason}` : head
}

function agentDayRow(agent: AgentIndexRow, schedules: ScheduleRow[]): AgentDayRow {
  const own = schedules.filter((s) => s.agent_id === agent.id && needsAttention(s))
  const withFix = own.find((s) => s.attention_summary?.fix?.href)
  const fix = withFix?.attention_summary?.fix
  const agentHref = `/agents?open=${encodeURIComponent(agent.id)}`
  const summary = (withFix ?? own[0])?.attention_summary
  const issues = own.flatMap((s) => s.connection_issues ?? [])
  const reconnect =
    summary?.last_error_code === 'mcp_auth_failed'
      ? issues[0]
      : issues.find((issue) => issue.kind === 'expired')
  const message = summary?.last_message
    ? humanRunMessage(summary.last_error_code, summary.last_message)
    : undefined
  return {
    key: `agent:${agent.id}`,
    at: latest([...own.map((s) => s.attention_summary?.last_at), agent.updated_at]),
    agent,
    title: agent.name,
    sub: own.length > 1 ? severalSchedules(own) : message?.trim() || agentStatusLabel(agent),
    adminFix: own.some((s) => s.attention_summary?.fix?.kind === 'admin'),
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
  about?: ChatAbout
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
  about?: Extract<ChatAbout, { kind: 'meeting' }>
}

export interface DayTask {
  id: string
  title: string
  due?: string | null
  status?: string
  about?: Extract<ChatAbout, { kind: 'issue' }>
}

const SHORT_MEETING_MS = 5 * 60_000

const worthABrief = (meeting: DayMeeting) => {
  if (meeting.about && !meeting.about.attendees?.length) return false
  const start = toDate(meeting.start)?.getTime()
  const end = toDate(meeting.end)?.getTime()
  return start === undefined || end === undefined || end - start > SHORT_MEETING_MS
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

const MIN_PREVIOUS = 5

const meaningfulBase = (previous: number | null | undefined) =>
  previous !== null && previous !== undefined && previous >= MIN_PREVIOUS

function pinQuestion(
  pins: HomePin[],
  tones: ('good' | 'bad' | 'neutral')[],
): PersonalSuggestion | null {
  const moves = pins.flatMap((pin) => {
    if (!pin.available || !pin.last_value) return []
    const { state, previous } = tileView(pin.last_value)
    if (state.kind !== 'ready' || !state.change) return []
    if (state.change.against !== 'target' && !meaningfulBase(previous)) return []
    const { movement, tone } = state.change
    if ((movement !== 'up' && movement !== 'down') || !tones.includes(tone)) return []
    return [{ pin, change: state.change, movement, size: state.change.size?.amount ?? 0 }]
  })
  const pick = moves.sort((a, b) => b.size - a.size)[0]
  if (!pick) return null
  const label = tileLabel(pick.pin.query_name, pick.pin.query_description)
  return {
    id: `number:${pick.pin.id}`,
    kind: 'number',
    label: numberQuestion(label, pick.change, pick.movement),
    reason: `Your number · ${label}`,
    tone: pick.change.tone === 'bad' ? 'bad' : 'violet',
  }
}

function staleQuestion(pins: HomePin[]): PersonalSuggestion | null {
  const pin = pins.find((p) => p.available && p.last_value && tileView(p.last_value).stale)
  if (!pin) return null
  const label = tileLabel(pin.query_name, pin.query_description)
  return {
    id: `stale:${pin.id}`,
    kind: 'number',
    label: `Why hasn’t ${subjectOf(label)} updated lately?`,
    reason: `Your number · ${label}`,
    tone: 'neutral',
  }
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
    about: overdue.about,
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
      return start !== undefined && start > at && start - at <= SOON_MS && worthABrief(m)
    })
    .sort((a, b) => Date.parse(a.start) - Date.parse(b.start))[0]
  if (!next) return null
  return {
    id: `meeting:${next.id}`,
    kind: 'meeting',
    label: briefLabel(keepAcronyms(next.title.trim())),
    reason: `Meeting at ${clock(toDate(next.start)!)}`,
    tone: 'info',
    about: next.about,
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

export const STARTER_MAX = 60

function reportQuestion(results: AgentResult[]): PersonalSuggestion | null {
  const report = results[0]
  if (!report) return null
  const headline = reportHeadline(report.run.summary)
  const name = report.schedule.name
  const finding =
    headline && !WORK_DONE.test(headline)
      ? unquote(withoutFigure(headline, keyFigure(headline)))
      : null
  const behind = finding ? `What’s behind “${finding}” in the ${name} report?` : null
  return {
    id: `report:${report.run.id}`,
    kind: 'report',
    label:
      behind && behind.length <= STARTER_MAX ? behind : `What did the latest ${name} report find?`,
    reason: `From ${name}`,
    tone: 'good',
  }
}

export function personalSuggestions({
  pins,
  results,
  chats = [],
  day = {},
  now = new Date(),
}: {
  pins: HomePin[]
  results: AgentResult[]
  chats?: LastChat[]
  day?: DaySignals
  now?: Date
}): PersonalSuggestion[] {
  const recent = chats.filter(isResumableChat)
  const asked = (label: string) => recent.some((chat) => sameQuestion(chat.title!, label))
  const urgent = pinQuestion(pins, ['bad']) ?? staleQuestion(pins)
  const candidates = [
    urgent,
    taskQuestion(day.tasks ?? [], now),
    meetingQuestion(day.meetings ?? [], now),
    agentQuestion(day.agents ?? [], day.needs ?? []),
    reportQuestion(results),
    urgent ? null : pinQuestion(pins, ['good', 'neutral']),
  ]
  return candidates.filter((c): c is PersonalSuggestion => !!c && !asked(c.label))
}

export function subjectOf(label: string): string {
  const plain = label.replace(/\s+vs\.?\s+target$/i, '').trim()
  const first = plain.split(/\s+/)[0] ?? ''
  return first.length > 1 && first === first.toUpperCase()
    ? plain
    : plain.charAt(0).toLowerCase() + plain.slice(1)
}

export function numberQuestion(
  label: string,
  change: Pick<MetricChange, 'against' | 'size'>,
  movement: 'up' | 'down',
): string {
  const subject = subjectOf(label)
  const size = change.size
  const figure = size
    ? `${Number.isInteger(size.amount) || size.amount >= 10 ? Math.round(size.amount) : formatNumber(size.amount, { digits: 1, fixed: true })}${size.unit === 'pt' ? ' pt' : '%'}`
    : null
  if (change.against === 'target')
    return figure
      ? `Why did ${subject} come in ${figure} ${movement === 'up' ? 'over' : 'under'} target?`
      : `Why did ${subject} come in ${movement === 'up' ? 'over' : 'under'} target?`
  const way = movement === 'up' ? 'up' : 'down'
  return figure ? `Why did ${subject} go ${way} ${figure}?` : `Why did ${subject} go ${way}?`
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
export const NUMBERS_ID = 'home-numbers'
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

export interface SuggestedNumber {
  key: string
  label: string
  value: string
  href: string
  at: string
  change?: MetricChange
  stale: boolean
  staleWhy?: 'running' | 'failed'
  agentId: string
  headline: string
  before?: string
  summary?: string
}

const SCALE: Record<string, number> = { k: 1e3, m: 1e6 }

export function figureAmount(figure: string | null): { amount: number; unit: string } | null {
  if (!figure) return null
  const text = figure.replace(/−/g, '-')
  const match = /([-+]?)[€$£]?\s?(\d[\d,]*(?:\.\d+)?)\s?([kKmM](?![A-Za-z]))?/.exec(text)
  if (!match) return null
  const sign = match[1] === '-' ? -1 : 1
  const amount =
    sign * Number(match[2]!.replace(/,/g, '')) * (SCALE[match[3]?.toLowerCase() ?? ''] ?? 1)
  if (!Number.isFinite(amount)) return null
  const unit = text.includes('%') ? '%' : (/[€$£]|EUR|USD|GBP|CZK/.exec(text)?.[0] ?? '')
  return { amount, unit }
}

const nounAfter = (headline: string | null, figure: string | null) => {
  if (!headline || !figure) return ''
  const at = headline.indexOf(figure)
  if (at < 0) return ''
  return /^\s*([A-Za-z]+)/.exec(headline.slice(at + figure.length))?.[1]?.toLowerCase() ?? ''
}

export function figureChange(
  current: { headline: string | null; figure: string | null },
  previous: { headline: string | null; figure: string | null },
): MetricChange | undefined {
  const now = figureAmount(current.figure)
  const before = figureAmount(previous.figure)
  if (!now || !before || now.unit !== before.unit) return undefined
  if (
    !now.unit &&
    nounAfter(current.headline, current.figure) !== nounAfter(previous.headline, previous.figure)
  )
    return undefined
  if (now.amount === before.amount) return undefined
  const movement = now.amount > before.amount ? 'up' : 'down'
  if (now.unit === '%') {
    const points = now.amount - before.amount
    return {
      movement,
      tone: 'neutral',
      text: `${points > 0 ? '+' : '−'}${formatNumber(Math.abs(points), { digits: 1, fixed: true })} pt vs last report`,
      size: { amount: Math.abs(points), unit: 'pt' },
    }
  }
  const change = changeOf(now.amount, {
    previous: before.amount,
    target: null,
    good: null,
    unit: null,
    series: false,
  })
  return change && { ...change, text: change.text.replace('vs previous', 'vs last report') }
}

const SETTLED = new Set(['succeeded'])
const STILL_GOING = new Set(['running', 'queued'])
const RUN_GRACE_MS = 3 * 60 * 60 * 1000

export function staleReason(
  schedule: ScheduleRow,
  success: string,
  now: Date = new Date(),
): 'running' | 'failed' | null {
  const run = schedule.last_run
  if (!run || run.id === schedule.last_success?.id) return null
  const at = run.finished_at ?? run.started_at
  if (!at || Date.parse(at) <= Date.parse(success)) return null
  if (SETTLED.has(run.status)) return null
  if (STILL_GOING.has(run.status))
    return now.getTime() - Date.parse(run.started_at ?? at) > RUN_GRACE_MS ? 'running' : null
  return 'failed'
}

export function staleSince(
  schedule: ScheduleRow,
  success: string,
  now: Date = new Date(),
): boolean {
  return staleReason(schedule, success, now) !== null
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

export function suggestedNumbers(
  results: AgentResult[],
  room: number,
  now: Date = new Date(),
): SuggestedNumber[] {
  if (room <= 0) return []
  const out: SuggestedNumber[] = []
  for (const { run, schedule } of results) {
    const headline = reportHeadline(run.summary)
    const value = keyFigure(headline)
    if (!headline || !value || WORK_DONE.test(headline)) continue
    const before = reportHeadline(schedule.previous_success?.summary)
    out.push({
      key: `report:${schedule.id}`,
      label: schedule.name,
      value,
      href: `/agents?open=${encodeURIComponent(schedule.agent_id)}&run=${encodeURIComponent(run.id)}`,
      at: run.finished_at!,
      change: figureChange(
        { headline, figure: value },
        { headline: before, figure: keyFigure(before) },
      ),
      stale: staleSince(schedule, run.finished_at!, now),
      staleWhy: staleReason(schedule, run.finished_at!, now) ?? undefined,
      agentId: schedule.agent_id,
      headline,
      before: before ?? undefined,
      summary: run.summary?.trim() || undefined,
    })
    if (out.length >= room) break
  }
  return out
}

export interface RecentArtifact {
  id: string
  owner_name?: string | null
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
  artifact.cover_url && artifact.cover_source && artifact.cover_source !== 'generated'
    ? artifact.cover_url
    : null

export function recentArtifacts(
  artifacts: RecentArtifact[],
  now: Date = new Date(),
  shared = false,
): RecentArtifactCard[] {
  const rows = artifacts.filter((a) => a.title?.trim())
  return (
    shared
      ? rows
      : rows.sort(
          (a, b) => (Date.parse(b.updated_at ?? '') || 0) - (Date.parse(a.updated_at ?? '') || 0),
        )
  )
    .slice(0, PICKUP_SHOWN)
    .map((a) => ({
      key: a.id,
      title: a.title!.trim(),
      href: `/artifacts/${encodeURIComponent(a.id)}`,
      seed: a.id,
      cover: ownCover(a),
      meta: [
        (shared ? a.owner_name?.trim() : undefined) ||
          a.created_by_agent_name?.trim() ||
          (shared ? undefined : 'You'),
        relativeAgo(a.updated_at, now),
      ]
        .filter(Boolean)
        .join(' · '),
    }))
}

export function seesNoData({
  summary,
  pins,
  tables,
  needs,
  updates,
}: {
  summary: HomeSummary
  pins: HomePin[] | undefined
  tables: { source_type?: string | null }[] | undefined
  needs: number | undefined
  updates: number | undefined
}): boolean {
  if (!pins || !tables || !summary.schedules || !summary.agents) return false
  if (pins.length > 0) return false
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
  sub?: string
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
      sub: item.body?.trim() || undefined,
      at: item.created_at,
      href: `/inbox?tab=updates&item=${encodeURIComponent(item.id)}`,
    })),
    more: Math.max(0, (unreadTotal ?? unread.length) - Math.min(unread.length, NEW_SHOWN)),
    total: Math.max(unreadTotal ?? 0, unread.length),
  }
}
