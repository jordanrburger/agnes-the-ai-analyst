import { describe, expect, it } from 'vitest'
import { WORKFLOW_WORKING_COPY_MESSAGE, workingCopyFrom } from '../chat/workflowPropose'
import { pageAbout, runSummary } from './designerPage'
import type { WorkflowRunDetail } from './types'

const FAILED = {
  run: {
    id: 'wfr_f353',
    mode: 'live',
    state: 'rejected',
    error: 'step send: the approval was denied',
    started_at: '2026-11-23T10:00:00Z',
    finished_at: '2026-11-23T10:01:00Z',
  },
  steps: [
    {
      id: 'st-1',
      step_path: 'send',
      state: 'failed',
      decision: { rejected: true, error: 'the approval was denied' },
    },
  ],
  invocations: [
    {
      id: 'inv-1',
      step_run_id: 'st-1',
      approvals: [
        {
          id: 'ap-1',
          stage: 1,
          policy: 'agent',
          state: 'denied',
          decided_via: 'agent',
          decision_reason: 'the approver could not answer: LLMTruncatedError',
          decision_code: 'approver_unavailable',
        },
      ],
    },
  ],
} as unknown as WorkflowRunDetail

describe('designer page context', () => {
  it('sums up a run with its steps and each approval’s reason and code', () => {
    const text = runSummary(FAILED)
    expect(text).toContain('Run wfr_f353 (live): rejected')
    expect(text).toContain('- step send: failed (rejected): the approval was denied')
    expect(text).toContain(
      '- approval of send, stage 1 (agent): denied via agent: the approver could not answer: LLMTruncatedError (approver_unavailable)',
    )
  })

  it('names the open run, the runs list or the tab in the chip', () => {
    const base = { runs: undefined, version: null, head: 5 }
    const run = pageAbout({
      ...base,
      tab: 'runs',
      runId: 'wfr_f353',
      run: FAILED,
      now: new Date('2026-11-23T12:00:00Z'),
    })
    expect(run?.about.title).toMatch(/^live run · .+ \(failed\)$/)
    expect(run?.about.title).not.toContain('wfr_f353')
    expect(run?.about.hint).toBeUndefined()
    expect(run?.context).toMatchObject({ tab: 'runs', run_id: 'wfr_f353' })
    expect(pageAbout({ ...base, tab: 'runs', runId: null, run: undefined })?.about.title).toBe(
      'runs',
    )
    expect(
      pageAbout({ ...base, tab: 'definition', runId: null, run: undefined })?.about.title,
    ).toBe('version 5')
    expect(pageAbout({ ...base, tab: 'diagram', runId: null, run: undefined })?.about.title).toBe(
      'the design',
    )
  })

  it('says which version the Versions tab shows, not always the newest', () => {
    const base = { runs: undefined, version: null, head: 5, runId: null, run: undefined }
    const older = pageAbout({ ...base, tab: 'definition', shownVersion: 3 })
    expect(older?.about.title).toBe('version 3 (not the newest)')
    expect(older?.context).toEqual({ tab: 'definition', version: 3 })
    expect(pageAbout({ ...base, tab: 'definition', shownVersion: null })?.context).toEqual({
      tab: 'definition',
      version: 5,
    })
  })

  it('passes a valid page through the frame and drops a bad one', () => {
    const copy = (page: unknown) =>
      workingCopyFrom(
        {
          type: WORKFLOW_WORKING_COPY_MESSAGE,
          artifactId: 'w',
          baseVersion: 2,
          yaml: 'a: 1',
          page,
        },
        'w',
      )
    expect(copy({ tab: 'runs', run_id: 'wfr_f353', summary: 'x' })?.page).toEqual({
      tab: 'runs',
      run_id: 'wfr_f353',
      summary: 'x',
    })
    expect(copy({ tab: 'inbox' })?.page).toBeUndefined()
  })
})

describe('a run that waits for someone else', () => {
  const waiting = (you: boolean) =>
    ({
      run: { id: 'wfr_w1', mode: 'live', state: 'running', started_at: '2026-11-23T10:00:00Z' },
      steps: [
        {
          id: 'st-1',
          step_path: 'ask',
          state: 'running',
          waits_for: { kind: 'question', who: 'person', name: 'Bo Lindqvist', you },
        },
      ],
      invocations: [],
    }) as unknown as WorkflowRunDetail
  const title = (you: boolean) =>
    pageAbout({
      runs: undefined,
      version: null,
      head: 5,
      tab: 'runs',
      runId: 'wfr_w1',
      run: waiting(you),
      now: new Date('2026-11-23T12:00:00Z'),
    })?.about.title

  it('names whom it waits for, and says you only when it waits for the viewer', () => {
    expect(title(false)).toMatch(/\(waiting for Bo Lindqvist\)$/)
    expect(title(true)).toMatch(/\(waiting for you\)$/)
  })
})
