import { describe, expect, it } from 'vitest'
import { runMark } from './runs'
import {
  filterKey,
  GROUP_LABEL,
  groupOf,
  defaultRange,
  parseFilters,
  rangeTooLong,
  runQuery,
  searchParams,
  windowInstants,
  type RunGroup,
} from './runsFilter'

describe('run filters', () => {
  it('turns local calendar days into instants of local midnight, never plus 24 hours', () => {
    const { since, until } = windowInstants('2026-03-28', '2026-03-29')
    expect(since).toBe(new Date(2026, 2, 28).toISOString())
    expect(until).toBe(new Date(2026, 2, 30).toISOString())
    const crossing = windowInstants('2026-10-24', '2026-10-25')
    expect(crossing.until).toBe(new Date(2026, 9, 26).toISOString())
  })

  it('makes the default window 30 inclusive calendar days ending today', () => {
    expect(defaultRange('2026-10-28')).toEqual({ since: '2026-09-29', until: '2026-10-28' })
    expect(defaultRange('2026-03-30').since).toBe('2026-03-01')
  })

  it('refuses a range longer than a year instead of cutting it', () => {
    expect(rangeTooLong({ since: '2025-10-29', until: '2026-10-28' })).toBe(false)
    expect(rangeTooLong({ since: '2025-10-28', until: '2026-10-28' })).toBe(true)
  })

  it('keeps the filters in the address and drops the defaults', () => {
    const today = '2026-10-28'
    expect(searchParams(parseFilters({}, today), today)).toEqual({})
    const filters = parseFilters(
      {
        mode: 'test',
        status: 'failed,running,bogus',
        since: '2026-10-01',
        until: '2026-10-10',
      },
      today,
    )
    expect(filters).toEqual({
      view: 'test',
      groups: ['running', 'failed'],
      since: '2026-10-01',
      until: '2026-10-10',
    })
    expect(searchParams(filters, today)).toEqual({
      mode: 'test',
      status: 'running,failed',
      since: '2026-10-01',
      until: '2026-10-10',
    })
  })

  it('sends no status when none is picked and puts every filter in the query key', () => {
    const today = '2026-10-28'
    const base = runQuery(parseFilters({}, today))
    expect(base.status).toBeUndefined()
    expect(base.mode).toBeUndefined()
    const failed = runQuery(parseFilters({ status: 'failed' }, today))
    const live = runQuery(parseFilters({ mode: 'live' }, today))
    const keys = new Set([filterKey(base), filterKey(failed), filterKey(live)])
    expect(keys.size).toBe(3)
  })

  it('shows a run in the group whose mark it carries, for every state and cancel flag', () => {
    const states = [
      'queued',
      'running',
      'waiting_for_approval',
      'blocked',
      'outcome_unknown',
      'failed',
      'rejected',
      'cancelled',
      'succeeded',
    ]
    for (const state of states) {
      for (const cancel of [null, '2026-10-27T08:00:00Z']) {
        const run = { state, cancel_requested_at: cancel }
        const group = groupOf(run) as RunGroup
        const mark = runMark(run)
        const open = !['failed', 'rejected', 'cancelled', 'succeeded'].includes(state)
        const expected: RunGroup =
          open && cancel
            ? 'running'
            : state === 'queued' || state === 'running'
              ? 'running'
              : ['waiting_for_approval', 'blocked', 'outcome_unknown'].includes(state)
                ? 'needs_you'
                : group
        expect(group).toBe(expected)
        if (group === 'running') expect(mark.tone).toBe('running')
        else if (group === 'needs_you') expect(mark.tone).toBe('needs-you')
        else if (group === 'failed') expect(mark.tone).toBe('failed')
        else expect(mark.label).toBe(GROUP_LABEL[group])
      }
    }
  })
})
