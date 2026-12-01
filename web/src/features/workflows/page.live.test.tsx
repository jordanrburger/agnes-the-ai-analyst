import { screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { failedStreak, laterRunSince } from './pageNotes'
import { runElapsed } from './runs'
import { runName, runOutcome } from './RunStrip'
import { APPROVAL, RUN_LIVE, RUN_TEST, WF_ID } from './testing/fixtures'
import { json, renderAt, stubFetch } from './testing/harness'
import type { WorkflowRun } from './types'

vi.mock('../../patterns/FlowDiagram', () => ({
  FlowDiagram: () => <div data-testid="diagram" />,
}))

stubFetch()

const PAGE = `/workflows/${WF_ID}`

const run = (over: Partial<WorkflowRun>): WorkflowRun => ({ ...RUN_LIVE, ...over }) as WorkflowRun

describe('workflow page after the live check', () => {
  it('says in words that a linked run does not exist when there is no other run to show', async () => {
    renderAt(`${PAGE}?tab=runs&run=run-gone`, {
      [`GET /api/workflows/${WF_ID}/runs`]: () => json({ data: [] }),
      'GET /api/workflow-runs/run-gone': () =>
        json({ detail: { error: 'not_found', message: 'no such run' } }, 404),
    })
    expect(
      await screen.findByText('That run does not exist any more, or the link to it is wrong.'),
    ).toBeInTheDocument()
    expect(screen.queryByText('no such run')).not.toBeInTheDocument()
  })

  it('marks a run that waits for you as Needs you in All runs, without saying it is running', async () => {
    renderAt(`${PAGE}?tab=runs&all=1`, {
      [`GET /api/workflows/${WF_ID}/runs`]: () => json({ data: [RUN_LIVE] }),
      'GET /api/workflow-approvals': () => json({ data: [APPROVAL] }),
    })
    expect(await screen.findByText('Needs you')).toBeInTheDocument()
    expect(screen.queryByText(/running for/)).not.toBeInTheDocument()
  })

  it('hides the last-run-failed note once a newer run has started', () => {
    const failed = run({ id: 'run-failed', state: 'failed', started_at: '2026-10-27T07:00:00Z' })
    const streak = failedStreak([failed], 'a-1')
    expect(laterRunSince([failed], streak)).toBe(false)
    const newer = run({ ...RUN_TEST, id: 'run-new', state: 'running', finished_at: null })
    expect(laterRunSince([newer, failed], streak)).toBe(true)
  })

  it('tells apart two runs started in the same minute', () => {
    const now = new Date('2026-10-27T09:00:00Z')
    const one = run({ id: 'wfr_aaaaaa111', started_at: '2026-10-27T08:00:05Z' })
    const two = run({ id: 'wfr_bbbbbb222', started_at: '2026-10-27T08:00:40Z' })
    expect(runName(one, now, [one, two])).not.toBe(runName(two, now, [one, two]))
    expect(runName(one, now, [one, two])).toMatch(/aaaaaa$/)
    expect(runName(one, now, [one])).not.toMatch(/aaaaaa/)
  })

  it('says how long ago a waiting run started, not that it is running', () => {
    const now = new Date('2026-10-27T10:00:01Z')
    expect(runElapsed(RUN_LIVE, now, true)).toMatch(/^started 2\sh ago$/)
    expect(runElapsed(RUN_LIVE, now)).toMatch(/^running for/)
  })

  it('names a refusal only when the run itself ended rejected', () => {
    const answered = run({ state: 'succeeded', finished_at: '2026-10-27T08:05:00Z' })
    expect(
      runOutcome(answered, [{ state: 'succeeded', output: { answer: 'Rejected: x' } }]),
    ).toBeNull()
    const refused = run({ state: 'rejected', finished_at: '2026-10-27T08:05:00Z' })
    expect(
      runOutcome(refused, [
        { state: 'failed', approval: { outcome: 'denied', reason: 'Risks section is too vague' } },
      ]),
    ).toBe('Rejected: Risks section is too vague')
    expect(runOutcome(refused, [])).toBe('Rejected')
  })
})
