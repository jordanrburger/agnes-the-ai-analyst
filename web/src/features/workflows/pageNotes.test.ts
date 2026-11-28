import { describe, expect, it } from 'vitest'
import {
  failedRunAsk,
  failedStreak,
  failedStreakTitle,
  noteRow,
  pausedAfterFailures,
  redChecks,
  redCheckTitle,
  waitingTitle,
} from './pageNotes'
import type { WorkflowCheck, WorkflowRun } from './types'

const run = (id: string, state: string, at: string, mode = 'live') =>
  ({ id, state, mode, created_at: at, started_at: at }) as WorkflowRun

describe('page notes', () => {
  it('counts consecutive failed live runs, newest first, ignoring test runs', () => {
    const streak = failedStreak([
      run('a', 'succeeded', '2026-11-20T08:00:00Z'),
      run('c', 'failed', '2026-11-22T08:00:00Z'),
      run('t', 'succeeded', '2026-11-23T08:00:00Z', 'test'),
      run('b', 'failed', '2026-11-21T08:00:00Z'),
    ])
    expect(streak).toEqual({ count: 2, runId: 'c' })
    expect(failedStreakTitle(streak!)).toBe('The last 2 live runs failed')
  })

  it('counts only live runs of the active activation', () => {
    const of = (id: string, state: string, at: string, activation: string) =>
      ({ ...run(id, state, at), activation_id: activation }) as WorkflowRun
    const rows = [
      of('old', 'failed', '2026-11-20T08:00:00Z', 'act_1'),
      of('older', 'failed', '2026-11-19T08:00:00Z', 'act_1'),
    ]
    expect(failedStreak(rows, 'act_1')).toEqual({ count: 2, runId: 'old' })
    expect(failedStreak(rows, 'act_2')).toBeNull()
    expect(failedStreak(rows, null)).toBeNull()
  })

  it('says nothing when the newest live run did not fail', () => {
    expect(
      failedStreak([
        run('a', 'failed', '2026-11-20T08:00:00Z'),
        run('b', 'running', '2026-11-21T08:00:00Z'),
      ]),
    ).toBeNull()
  })

  it('says a pause after failures once, with the streak, and drops the paused check', () => {
    const streak = { count: 3, runId: 'r' }
    const failures = { reason: 'failure_threshold' }
    expect(pausedAfterFailures(failures, streak)).toBe('Paused after the last 3 live runs failed')
    expect(pausedAfterFailures(failures, { count: 1, runId: 'r' })).toBe(
      'Paused after the last run failed',
    )
    expect(pausedAfterFailures(failures, null)).toBeNull()
    expect(pausedAfterFailures({ reason: 'owner_request' }, streak)).toBeNull()
    expect(pausedAfterFailures({ ...failures, deputy_name: 'Dana' }, streak)).toBeNull()

    const checks = [
      { code: 'workflow_paused', status: 'red', path: '' },
      { code: 'no_steps', status: 'red', path: '' },
    ] as WorkflowCheck[]
    expect(redChecks(checks, true).map((check) => check.code)).toEqual(['no_steps'])
    expect(redChecks(checks).map((check) => check.code)).toEqual(['workflow_paused', 'no_steps'])
  })

  it('lists a problem several steps share once, naming every step', () => {
    const missing = (step: string) =>
      ({
        code: 'agent_missing',
        status: 'red',
        kind: 'local',
        message: 'Finance agent is set to an agent that does not exist',
        path: `do.${step}.agent`,
        fix_text: 'Use an agent that exists',
        steps: step === 'brief' ? [{ id: 'brief', label: 'Brief' }] : [],
      }) as WorkflowCheck
    const rows = redChecks([
      missing('margin'),
      missing('brief'),
      missing('draft_prices'),
      { ...missing('margin'), code: 'data_table_missing', message: 'ax is not a table' },
    ])
    expect(rows.map((row) => row.code)).toEqual(['agent_missing', 'data_table_missing'])
    expect(rows[0]!.steps?.map((step) => step.id)).toEqual(['margin', 'brief', 'draft_prices'])
    expect(
      redChecks([
        { ...missing('margin'), message: '' },
        { ...missing('brief'), message: '' },
      ]),
    ).toHaveLength(2)
  })

  it('asks the designer about the failed run in words, then for a fix', () => {
    expect(
      failedRunAsk(
        { count: 3, runId: 'wfr_1' },
        {
          step: 'Long',
          code: 'budget_exhausted',
          reason: "'Long' stopped at its budget: spent $0.08 of $0.08",
        },
      ),
    ).toBe(
      "The last 3 live runs failed in a row; the newest is run wfr_1. Step 'Long' failed with code budget_exhausted: 'Long' stopped at its budget: spent $0.08 of $0.08. Find the cause and propose a fix to the definition.",
    )
    expect(failedRunAsk({ count: 1, runId: 'wfr_2' }, null)).toBe(
      'The last run failed (run wfr_2). Find the cause and propose a fix to the definition.',
    )
  })

  it('puts the fix first and keeps every other action on the row', () => {
    const fix = { label: 'Fix with the designer', onClick: () => {} }
    const open = { label: 'Open the run', href: '/r' }
    const resume = { label: 'Resume', onClick: () => {} }
    const row = noteRow({ id: 'p', tone: 'danger', title: 'Paused', actions: [fix, open, resume] })
    expect([row.action, row.secondary, row.more]).toEqual([fix, open, [resume]])
    expect(noteRow({ id: 'q', tone: 'warn', title: 'x', actions: [] }).action).toBeUndefined()
  })

  it('names the steps of a red check and counts what waits', () => {
    const check = { message: 'No grant', steps: [{ id: 'n', label: 'Notify' }] } as WorkflowCheck
    expect(redCheckTitle(check)).toBe('Notify: No grant')
    expect(waitingTitle(1)).toBe('1 approval or task waits for you')
    expect(waitingTitle(3)).toBe('3 approvals or tasks wait for you')
  })
})
