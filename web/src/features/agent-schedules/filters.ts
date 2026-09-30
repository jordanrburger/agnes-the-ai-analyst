import type { ScheduleRow, ScheduleShowFilter, ScheduleSort } from './types'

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
      return rows.filter((s) => s.agent_is_draft)
    case 'never':
      return rows.filter((s) => !s.last_run && !s.last_dispatch_status)
    case 'connection':
      return rows.filter((s) => s.connection_issues.length > 0)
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

export function sortSchedules(rows: ScheduleRow[], sort: ScheduleSort): ScheduleRow[] {
  const sorted = [...rows]
  switch (sort) {
    case 'next_asc':
      sorted.sort((a, b) => (a.next_run_at ?? '￿').localeCompare(b.next_run_at ?? '￿'))
      break
    case 'last_desc':
      sorted.sort((a, b) => (b.last_run_at ?? '').localeCompare(a.last_run_at ?? ''))
      break
    case 'name_asc':
      sorted.sort((a, b) => a.name.localeCompare(b.name))
      break
    case 'agent_asc':
      sorted.sort((a, b) => agentKey(a).localeCompare(agentKey(b)))
      break
  }
  return sorted
}
