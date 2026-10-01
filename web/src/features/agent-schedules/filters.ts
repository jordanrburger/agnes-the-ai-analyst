import type { ScheduleRow, ScheduleShowFilter, ScheduleSort } from './types'

const SHOW_FILTERS: readonly ScheduleShowFilter[] = [
  'attention',
  'failed',
  'running',
  'succeeded',
  'paused',
  'draft',
  'never',
  'connection',
]

export function parseShow(raw: unknown): ScheduleShowFilter | undefined {
  return SHOW_FILTERS.find((value) => value === raw)
}

function agentKey(s: ScheduleRow): string {
  return s.agent_name || s.agent_slug || s.agent_id
}

export function applyShow(rows: ScheduleRow[], show: ScheduleShowFilter): ScheduleRow[] {
  switch (show) {
    case 'attention':
      return rows.filter((s) => s.attention_count > 0)
    case 'failed':
      return rows.filter((s) => s.last_run?.status === 'failed')
    case 'running':
      return rows.filter((s) => ['running', 'queued'].includes(s.last_run?.status ?? ''))
    case 'succeeded':
      return rows.filter((s) => s.last_run?.status === 'succeeded')
    case 'paused':
      return rows.filter((s) => !s.enabled)
    case 'draft':
      return rows.filter((s) => s.enabled && s.agent_is_draft)
    case 'never':
      return rows.filter((s) => !s.last_run && !s.last_dispatch_status)
    case 'connection':
      return rows.filter((s) => Boolean(s.next_run_at) && s.connection_issues.length > 0)
    case 'all':
    default:
      return rows
  }
}

export function applyAgentSelection(
  rows: ScheduleRow[],
  selection: readonly string[],
): ScheduleRow[] {
  if (selection.length === 0) return rows
  return rows.filter((s) => selection.includes(agentKey(s)))
}

const lastRunAt = (s: ScheduleRow) => s.last_run?.started_at ?? s.last_run_at ?? ''

function compareBy(sort: ScheduleSort): (a: ScheduleRow, b: ScheduleRow) => number {
  switch (sort) {
    case 'next_asc':
      return (a, b) => (a.next_run_at ?? '￿').localeCompare(b.next_run_at ?? '￿')
    case 'last_desc':
      return (a, b) => lastRunAt(b).localeCompare(lastRunAt(a))
    case 'name_asc':
      return (a, b) => a.name.localeCompare(b.name)
    case 'agent_asc':
      return (a, b) => agentKey(a).localeCompare(agentKey(b))
  }
}

const needsYouFirst = (s: ScheduleRow) => (s.attention_count > 0 ? 0 : 1)

export function sortSchedules(rows: ScheduleRow[], sort: ScheduleSort): ScheduleRow[] {
  const compare = compareBy(sort)
  return [...rows].sort((a, b) => needsYouFirst(a) - needsYouFirst(b) || compare(a, b))
}
