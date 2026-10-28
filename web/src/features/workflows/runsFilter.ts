import { dayAfter, FINISHED_WORD, STATUS_WORDS } from '../../patterns'
import type { WorkflowRun } from './types'

export type RunView = 'all' | 'live' | 'test'
export type RunGroup = 'running' | 'needs_you' | 'failed' | 'stopped' | 'finished'

export const RUN_VIEWS: readonly { value: RunView; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'live', label: 'Live' },
  { value: 'test', label: 'Test' },
]

export const RUN_GROUPS: readonly RunGroup[] = [
  'running',
  'needs_you',
  'failed',
  'stopped',
  'finished',
]

export const GROUP_LABEL: Record<RunGroup, string> = {
  running: STATUS_WORDS.running,
  needs_you: STATUS_WORDS['needs-you'],
  failed: STATUS_WORDS.failed,
  stopped: STATUS_WORDS.stopped,
  finished: FINISHED_WORD,
}

export const DEFAULT_DAYS = 30
export const MAX_WINDOW_DAYS = 366

export interface RunFilters {
  view: RunView
  groups: RunGroup[]
  since: string
  until: string
}

export interface RunQuery {
  since: string
  until: string
  status?: RunGroup[]
  mode?: 'live' | 'test'
}

export function formatDay(date: Date): string {
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${date.getFullYear()}-${month}-${day}`
}

export function defaultRange(today: Date = new Date()): {
  since: string
  until: string
} {
  return {
    since: formatDay(
      new Date(today.getFullYear(), today.getMonth(), today.getDate() - DEFAULT_DAYS),
    ),
    until: formatDay(today),
  }
}

const DAY = /^\d{4}-\d{2}-\d{2}$/

export function parseFilters(
  search: Record<string, unknown>,
  today: Date = new Date(),
): RunFilters {
  const view: RunView = search.mode === 'live' || search.mode === 'test' ? search.mode : 'all'
  const named = typeof search.status === 'string' ? search.status.split(',') : []
  const groups = RUN_GROUPS.filter((group) => named.includes(group))
  const fallback = defaultRange(today)
  const since = typeof search.since === 'string' && DAY.test(search.since) ? search.since : ''
  const until = typeof search.until === 'string' && DAY.test(search.until) ? search.until : ''
  const range = since && until && since <= until ? { since, until } : fallback
  return { view, groups, ...range }
}

export function isDefault(filters: RunFilters, today: Date = new Date()): boolean {
  const range = defaultRange(today)
  return (
    filters.view === 'all' &&
    filters.groups.length === 0 &&
    filters.since === range.since &&
    filters.until === range.until
  )
}

export function searchParams(
  filters: RunFilters,
  today: Date = new Date(),
): Record<string, string> {
  const range = defaultRange(today)
  const params: Record<string, string> = {}
  if (filters.view !== 'all') params.mode = filters.view
  if (filters.groups.length > 0) params.status = filters.groups.join(',')
  if (filters.since !== range.since || filters.until !== range.until) {
    params.since = filters.since
    params.until = filters.until
  }
  return params
}

function localMidnight(day: string): Date {
  const [year, month, date] = day.split('-').map(Number) as [number, number, number]
  return new Date(year, month - 1, date)
}

export function windowInstants(since: string, until: string): { since: string; until: string } {
  const start = localMidnight(since)
  const end = localMidnight(dayAfter(until))
  const floor = new Date(end.getTime() - MAX_WINDOW_DAYS * 86_400_000)
  return {
    since: (start < floor ? floor : start).toISOString(),
    until: end.toISOString(),
  }
}

export function runQuery(filters: RunFilters): RunQuery {
  const query: RunQuery = windowInstants(filters.since, filters.until)
  if (filters.groups.length > 0) query.status = [...filters.groups]
  if (filters.view !== 'all') query.mode = filters.view
  return query
}

export function filterKey(query: RunQuery | null): string {
  return query
    ? JSON.stringify([query.since, query.until, query.status ?? [], query.mode ?? ''])
    : 'all'
}

export function groupOf(run: Pick<WorkflowRun, 'state' | 'cancel_requested_at'>): RunGroup | null {
  const open = ['queued', 'running', 'waiting_for_approval', 'blocked', 'outcome_unknown']
  if (open.includes(run.state) && run.cancel_requested_at) return 'running'
  switch (run.state) {
    case 'queued':
    case 'running':
      return 'running'
    case 'waiting_for_approval':
    case 'blocked':
    case 'outcome_unknown':
      return 'needs_you'
    case 'failed':
    case 'rejected':
      return 'failed'
    case 'cancelled':
      return 'stopped'
    case 'succeeded':
      return 'finished'
    default:
      return null
  }
}
