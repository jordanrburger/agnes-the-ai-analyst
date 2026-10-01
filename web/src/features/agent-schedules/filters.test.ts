import { describe, expect, it } from 'vitest'
import { applyAgentSelection, applyShow, parseShow, sortSchedules } from './filters'
import type { ScheduleRow } from './types'

function row(overrides: Partial<ScheduleRow>): ScheduleRow {
  return {
    agent_id: 'a1',
    agent_initials: 'AA',
    agent_is_draft: false,
    agent_kind: 'default',
    agent_name: 'Ada',
    agent_slug: 'ada',
    attention_count: 0,
    attention_run_ids: [],
    connection_issues: [],
    enabled: true,
    id: 's1',
    last_dispatch_status: null,
    last_job_id: null,
    last_run: null,
    last_run_at: null,
    name: 'Morning digest',
    next_run_at: null,
    prompt: null,
    run_count: 0,
    schedule: '0 9 * * *',
    schedule_label: null,
    ...overrides,
  }
}

describe('applyShow', () => {
  const rows = [
    row({ id: 'attn', attention_count: 1 }),
    row({
      id: 'failed',
      last_run: { id: 'r', status: 'failed', asks_owner: false, needs_attention: false },
    }),
    row({ id: 'paused', enabled: false }),
    row({ id: 'draft', agent_is_draft: true }),
    row({ id: 'never' }),
    row({
      id: 'conn',
      next_run_at: '2026-09-30T09:00:00Z',
      connection_issues: [{ id: 'c', name: 'x', kind: 'expired', href: '/x' }],
    }),
  ]
  it('returns everything for all', () => {
    expect(applyShow(rows, 'all')).toEqual(rows)
  })
  it('filters by each facet', () => {
    expect(applyShow(rows, 'attention').map((r) => r.id)).toEqual(['attn'])
    expect(applyShow(rows, 'failed').map((r) => r.id)).toEqual(['failed'])
    expect(applyShow(rows, 'paused').map((r) => r.id)).toEqual(['paused'])
    expect(applyShow(rows, 'draft').map((r) => r.id)).toEqual(['draft'])
    expect(applyShow(rows, 'connection').map((r) => r.id)).toEqual(['conn'])
  })
  it('leaves a paused draft out of draft', () => {
    const paused = row({ id: 'paused-draft', enabled: false, agent_is_draft: true })
    expect(applyShow([paused], 'draft')).toEqual([])
    expect(applyShow([paused], 'paused').map((r) => r.id)).toEqual(['paused-draft'])
  })
  it('counts a connection issue only on a schedule that will run', () => {
    const idle = row({
      id: 'idle',
      next_run_at: null,
      connection_issues: [{ id: 'c', name: 'x', kind: 'expired', href: '/x' }],
    })
    expect(applyShow([idle], 'connection')).toEqual([])
  })
  it('never means no run and no dispatch status', () => {
    expect(applyShow(rows, 'never').map((r) => r.id)).toEqual([
      'attn',
      'paused',
      'draft',
      'never',
      'conn',
    ])
  })
})

describe('parseShow', () => {
  it('accepts a known filter and rejects anything else', () => {
    expect(parseShow('attention')).toBe('attention')
    expect(parseShow('all')).toBeUndefined()
    expect(parseShow('bogus')).toBeUndefined()
    expect(parseShow(3)).toBeUndefined()
  })
})

describe('applyAgentSelection', () => {
  it('returns everything when nothing is selected', () => {
    const rows = [row({ id: 's1' })]
    expect(applyAgentSelection(rows, [])).toEqual(rows)
  })
  it('keeps only the selected agents', () => {
    const rows = [row({ id: 's1', agent_name: 'Ada' }), row({ id: 's2', agent_name: 'Bea' })]
    expect(applyAgentSelection(rows, ['Bea']).map((r) => r.id)).toEqual(['s2'])
  })
})

describe('sortSchedules', () => {
  it('sorts by name ascending', () => {
    const rows = [row({ id: 's1', name: 'Zed' }), row({ id: 's2', name: 'Ada' })]
    expect(sortSchedules(rows, 'name_asc').map((r) => r.id)).toEqual(['s2', 's1'])
  })
  it('sorts by next run ascending, pushing unscheduled last', () => {
    const rows = [
      row({ id: 's1', next_run_at: null }),
      row({ id: 's2', next_run_at: '2026-10-02T00:00:00Z' }),
      row({ id: 's3', next_run_at: '2026-10-01T00:00:00Z' }),
    ]
    expect(sortSchedules(rows, 'next_asc').map((r) => r.id)).toEqual(['s3', 's2', 's1'])
  })
  it('sorts by last run descending', () => {
    const rows = [
      row({ id: 's1', last_run_at: '2026-09-01T00:00:00Z' }),
      row({ id: 's2', last_run_at: '2026-09-29T00:00:00Z' }),
    ]
    expect(sortSchedules(rows, 'last_desc').map((r) => r.id)).toEqual(['s2', 's1'])
  })
  it('sorts a manual run by when it started, not the last scheduled tick', () => {
    const rows = [
      row({ id: 's1', last_run_at: '2026-09-20T00:00:00Z' }),
      row({
        id: 's2',
        last_run_at: '2026-09-01T00:00:00Z',
        last_run: {
          id: 'r',
          status: 'succeeded',
          asks_owner: false,
          needs_attention: false,
          started_at: '2026-09-30T00:00:00Z',
        },
      }),
    ]
    expect(sortSchedules(rows, 'last_desc').map((r) => r.id)).toEqual(['s2', 's1'])
  })
  it('sorts by agent ascending', () => {
    const rows = [row({ id: 's1', agent_name: 'Zed' }), row({ id: 's2', agent_name: 'Ada' })]
    expect(sortSchedules(rows, 'agent_asc').map((r) => r.id)).toEqual(['s2', 's1'])
  })
  it('keeps rows that need you above the chosen order', () => {
    const rows = [
      row({ id: 'a', name: 'Alpha' }),
      row({ id: 'z', name: 'Zulu', attention_count: 2 }),
    ]
    expect(sortSchedules(rows, 'name_asc').map((r) => r.id)).toEqual(['z', 'a'])
  })
})
