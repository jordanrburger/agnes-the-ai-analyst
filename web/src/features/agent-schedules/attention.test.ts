import { describe, expect, it, vi } from 'vitest'
import {
  fixActions,
  isStuck,
  needsAnAdmin,
  needsAttention,
  scheduleHealth,
  STUCK_AFTER_MS,
} from './attention'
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

const summary = (over: Partial<NonNullable<ScheduleRow['attention_summary']>>) =>
  ({
    count: 1,
    first_at: null,
    last_at: null,
    last_status: 'failed',
    all_failed: true,
    last_message: 'x',
    ...over,
  }) as NonNullable<ScheduleRow['attention_summary']>

describe('schedule attention', () => {
  it('needs the owner only when a run is waiting with a summary', () => {
    expect(needsAttention(row({}))).toBe(false)
    expect(needsAttention(row({ attention_count: 1, attention_summary: summary({}) }))).toBe(true)
  })

  it('answers a question in chat when the run has a conversation, and offers to edit the prompt', () => {
    const fixes = fixActions(
      row({
        attention_summary: summary({
          last_status: 'needs_input',
          fix: { kind: 'conversation', label: 'Answer', href: '/chat?session=x' },
        }),
      }),
      false,
      vi.fn(),
      vi.fn(),
    )
    expect(fixes.map((f) => f.label)).toEqual(['Answer in chat', 'Edit the prompt'])
  })

  it('retries once on a paused schedule and leaves an admin-only fix to an admin', () => {
    const onRetry = vi.fn()
    const paused = row({
      enabled: false,
      attention_summary: summary({ fix: { kind: 'retry', label: 'Try again' } }),
    })
    const [retry] = fixActions(paused, false, onRetry, vi.fn())
    expect(retry?.label).toBe('Try again once')
    retry?.onClick?.()
    expect(onRetry).toHaveBeenCalledWith(paused)
    const budget = row({
      attention_summary: summary({
        last_error_code: 'daily_budget',
        fix: { kind: 'admin', label: 'Ask an admin' },
      }),
    })
    expect(fixActions(budget, false, vi.fn(), vi.fn())).toEqual([])
    expect(needsAnAdmin(budget, false)).toBe(true)
    expect(fixActions(budget, true, vi.fn(), vi.fn())[0]?.label).toBe('Raise the daily budget')
  })
  it("reads a schedule's health from its own last run, grey when paused", () => {
    const last = (status: string) =>
      ({ last_run: { status, started_at: '2026-10-10T08:00:00Z' } }) as Partial<ScheduleRow>
    expect(scheduleHealth(row(last('failed')))).toMatchObject({
      tone: 'failed',
      label: 'Failed',
    })
    expect(scheduleHealth(row(last('running')), new Date('2026-10-10T08:10:00Z'))).toMatchObject({
      tone: 'running',
      label: 'Running',
      at: null,
    })
    expect(scheduleHealth(row(last('running')), new Date('2026-10-10T10:00:00Z'))).toMatchObject({
      tone: 'stuck',
      label: 'Running too long',
    })
    expect(scheduleHealth(row(last('succeeded')))).toMatchObject({
      tone: 'ready',
      label: 'Ready',
    })
    expect(scheduleHealth(row({ ...last('failed'), enabled: false }))).toMatchObject({
      tone: 'paused',
      label: 'Failed',
    })
    expect(scheduleHealth(row({}))).toMatchObject({ tone: 'scheduled', label: "Hasn't run yet" })
    expect(scheduleHealth(row(last('cancelled')))).toMatchObject({
      tone: 'stopped',
      label: 'Stopped',
    })
  })
})

describe('scheduleHealth with unhandled attention', () => {
  const failed = {
    last_run: { status: 'failed', started_at: '2026-10-10T08:00:00Z' },
  } as Partial<ScheduleRow>
  const flagged = {
    attention_count: 2,
    attention_summary: summary({ last_status: 'failed', all_failed: true, count: 2 }),
  }

  it('reads Needs you over Failed while the owner has not marked it handled', () => {
    expect(scheduleHealth(row({ ...failed, ...flagged }))).toMatchObject({
      tone: 'needs-you',
      label: 'Needs you',
    })
  })

  it('stays Failed once handled or when nothing was flagged', () => {
    expect(
      scheduleHealth(row({ ...failed, attention_count: 0, attention_summary: null })),
    ).toMatchObject({ tone: 'failed', label: 'Failed' })
  })

  it('keeps a run in progress first and greys a paused one', () => {
    const running = {
      last_run: { status: 'running', started_at: '2026-10-10T08:00:00Z' },
    } as Partial<ScheduleRow>
    expect(
      scheduleHealth(row({ ...running, ...flagged }), new Date('2026-10-10T08:05:00Z')),
    ).toMatchObject({ tone: 'running' })
    expect(scheduleHealth(row({ ...failed, ...flagged, enabled: false }))).toMatchObject({
      tone: 'paused',
      label: 'Needs you',
    })
  })
})

describe('isStuck', () => {
  const now = new Date('2026-10-11T12:00:00Z')
  const started = (msAgo: number, status = 'running') =>
    row({
      last_run: {
        id: 'r1',
        status,
        started_at: new Date(now.getTime() - msAgo).toISOString(),
      } as ScheduleRow['last_run'],
    })

  it('counts a run in progress for more than the threshold as stuck', () => {
    expect(isStuck(started(STUCK_AFTER_MS + 60_000), now)).toBe(true)
    expect(isStuck(started(19 * 3_600_000, 'queued'), now)).toBe(true)
  })

  it('leaves a recent run, a finished run and no run alone', () => {
    expect(isStuck(started(STUCK_AFTER_MS - 60_000), now)).toBe(false)
    expect(isStuck(started(19 * 3_600_000, 'failed'), now)).toBe(false)
    expect(isStuck(row({}), now)).toBe(false)
  })
})
