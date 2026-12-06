import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { APPROVAL, RUN_LIVE, RUN_LIVE_DETAIL, WF_ID } from './testing/fixtures'
import { bodyOf, json, renderAt, requestsTo, stubFetch } from './testing/harness'

vi.mock('../../patterns/FlowDiagram', () => ({ FlowDiagram: () => null }))
vi.mock('../../patterns/ProseBlocks', () => ({
  DiagramFigure: ({ source }: { source: string }) => <pre>{source}</pre>,
}))

stubFetch()

const RUN_PAGE = `/workflows/${WF_ID}?tab=runs&run=${RUN_LIVE.id}`
const STEP = {
  run_id: RUN_LIVE.id,
  branch: '',
  iteration: 0,
  attempts: 1,
  max_attempts: 1,
  output: null,
  started_at: '2026-10-27T08:00:02Z',
  finished_at: null,
}
const TASK = {
  id: 'wht-1',
  artifact_id: WF_ID,
  run_id: RUN_LIVE.id,
  step: 'triage',
  task: 'Is the triage right?',
  answer_schema: {
    type: 'object',
    properties: { note: { type: 'string' } },
    required: ['note'],
  },
  test_run: false,
  expires_at: '2030-01-01T00:00:00Z',
  created_at: '2029-12-30T00:00:00Z',
}

function runWith(step: Record<string, unknown>) {
  return () => json({ ...RUN_LIVE_DETAIL, invocations: [], steps: [{ ...STEP, ...step }] })
}

const ASKING = {
  id: 'sr-triage',
  step_path: 'triage',
  state: 'running',
  decision: { waiting: 'human', detail: { task_id: 'wht-1' } },
}

describe('A step that waits on the run page', () => {
  it('takes the answer of the person it waits for and refreshes the run', async () => {
    renderAt(RUN_PAGE, {
      'GET /api/workflow-runs/run-live': runWith({
        ...ASKING,
        waits_for: { kind: 'question', who: 'person', name: 'Tester', you: true },
      }),
      'GET /api/workflow-tasks': () => json({ data: [TASK] }),
      'POST /api/workflow-tasks/wht-1/answer': () =>
        json({ id: 'wht-1', state: 'answered', answered_at: null }),
    })
    expect(await screen.findByText('Is the triage right?')).toBeInTheDocument()
    expect(screen.getByText(/waits for you/)).toBeInTheDocument()
    const runReads = requestsTo('GET', '/api/workflow-runs/run-live').length
    fireEvent.change(screen.getByLabelText('Note'), { target: { value: 'Pass it on' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send answer' }))
    await waitFor(() =>
      expect(requestsTo('POST', '/api/workflow-tasks/wht-1/answer')).toHaveLength(1),
    )
    expect(await bodyOf('POST', '/api/workflow-tasks/wht-1/answer')).toEqual({
      answer: { note: 'Pass it on' },
    })
    await waitFor(() =>
      expect(requestsTo('GET', '/api/workflow-runs/run-live').length).toBeGreaterThan(runReads),
    )
  })

  it('asks for a required note before Approve sends the decision', async () => {
    renderAt(RUN_PAGE, {
      'GET /api/workflow-runs/run-live': runWith({
        ...ASKING,
        waits_for: { kind: 'question', who: 'person', name: 'Tester', you: true },
      }),
      'GET /api/workflow-tasks': () =>
        json({
          data: [
            {
              ...TASK,
              answer_schema: {
                type: 'object',
                properties: { note: { type: 'string' }, approved: { type: 'boolean' } },
                required: ['note', 'approved'],
              },
            },
          ],
        }),
      'POST /api/workflow-tasks/wht-1/answer': () =>
        json({ id: 'wht-1', state: 'answered', answered_at: null }),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    expect(screen.getByText(/needs a note with your answer/)).toBeInTheDocument()
    expect(requestsTo('POST', '/api/workflow-tasks/wht-1/answer')).toHaveLength(0)
    const note = screen.getByRole('textbox', { name: 'Note' })
    expect(note).toHaveAttribute('aria-required', 'true')
    expect(screen.queryByText('Note (optional)')).not.toBeInTheDocument()
    fireEvent.change(note, { target: { value: 'Go ahead' } })
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }))
    await waitFor(() =>
      expect(requestsTo('POST', '/api/workflow-tasks/wht-1/answer')).toHaveLength(1),
    )
    expect(await bodyOf('POST', '/api/workflow-tasks/wht-1/answer')).toEqual({
      answer: { approved: true, note: 'Go ahead' },
    })
  })

  it('approves the action that waits for the viewer from its step', async () => {
    const planned = {
      id: 'inv-notify',
      run_id: RUN_LIVE.id,
      step_run_id: 'sr-notify',
      contract_name: 'slack.post_message',
      effect: 'write',
      state: 'planned',
      attempts: [],
      receipts: [],
    }
    renderAt(RUN_PAGE, {
      'GET /api/workflow-runs/run-live': () =>
        json({
          ...RUN_LIVE_DETAIL,
          invocations: [planned],
          steps: [
            {
              ...STEP,
              id: 'sr-notify',
              step_path: 'notify',
              state: 'waiting_for_approval',
              decision: { waiting: 'approval', detail: { approval_id: APPROVAL.id } },
              waits_for: { kind: 'approval', who: 'person', name: 'Tester', you: true },
            },
          ],
        }),
      [`POST /api/workflow-approvals/${APPROVAL.id}/decision`]: () =>
        json({ id: APPROVAL.id, state: 'approved', already_decided: false }),
    })
    const steps = await screen.findByRole('list', { name: 'Steps of this run' })
    fireEvent.click(await within(steps).findByRole('button', { name: 'Approve' }))
    expect(screen.queryByLabelText('slack.post_message receipts')).toBeNull()
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve' }))
    await waitFor(() =>
      expect(requestsTo('POST', `/api/workflow-approvals/${APPROVAL.id}/decision`)).toHaveLength(1),
    )
    expect(await bodyOf('POST', `/api/workflow-approvals/${APPROVAL.id}/decision`)).toEqual({
      decision: 'approve',
      payload_hash: APPROVAL.payload_hash,
    })
  })

  it('shows someone it does not wait for whom it waits for, with nothing to answer', async () => {
    renderAt(RUN_PAGE, {
      'GET /api/workflow-runs/run-live': runWith({
        ...ASKING,
        waits_for: { kind: 'question', who: 'person', name: 'Dana Doe', you: false },
      }),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Steps as a list' }))
    const steps = await screen.findByRole('list', { name: 'Steps of this run' })
    fireEvent.click(within(steps).getByRole('button', { name: /Triage/ }))
    expect(await screen.findByText('Waits for an answer from Dana Doe')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Send answer' })).not.toBeInTheDocument()
    expect(within(steps).queryByText(/waits for you/)).not.toBeInTheDocument()
  })
})
