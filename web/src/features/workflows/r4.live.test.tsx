import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { chipWidth } from '../../patterns/flowLayout'
import { diagramModel } from './diagram'
import { roleOf, mayOperate } from './useControls'
import { runOutcome } from './RunStrip'
import { stopRunBody } from './RunDetail'
import { overlayStatuses } from './RunOverlay'
import { TaskAnswerForm } from './TaskAnswerForm'
import { runFailure } from './runs'
import { RUN_LIVE, RUN_TEST, SHOW } from './testing/fixtures'
import type { WorkflowRun, WorkflowShow, WorkflowTask } from './types'

vi.mock('../../patterns/FlowDiagram', () => ({
  FlowDiagram: () => <div data-testid="diagram" />,
}))

const run = (over: Partial<WorkflowRun>): WorkflowRun => ({ ...RUN_LIVE, ...over }) as WorkflowRun

describe('the stop dialog names the run', () => {
  it('says whether it is a test run or a live one', () => {
    expect(stopRunBody(RUN_TEST as WorkflowRun)).toMatch(/^This is a test run/)
    expect(stopRunBody(RUN_LIVE as WorkflowRun)).toMatch(/^This is a live run/)
  })
})

describe('a rejected run', () => {
  it('says Rejected with the note only when the run itself ended rejected', () => {
    const refused = run({ state: 'rejected' })
    expect(
      runOutcome(refused, [
        { state: 'failed', approval: { outcome: 'denied', reason: 'Risks section is too vague' } },
      ]),
    ).toBe('Rejected: Risks section is too vague')
    const went = run({ state: 'succeeded' })
    expect(runOutcome(went, [{ state: 'succeeded', output: { answer: 'Rejected' } }])).toBeNull()
  })

  it('draws the refused step as stopped, not as failed', () => {
    const model = diagramModel({
      goal: 'x',
      do: [{ save: { agent: 'a', approval: { by: 'user' } } }],
    } as never)
    const key = [...model.info.values()].find((meta) => meta.stepKey)?.stepKey ?? 'save'
    const statuses = overlayStatuses(
      model,
      [
        {
          id: 's1',
          run_id: 'r1',
          step_path: key,
          branch: '',
          state: 'failed',
          decision: null,
          approval: { outcome: 'denied', reason: 'no', decided_by_name: 'Admin' },
        } as never,
      ],
      true,
    )
    const tones = Object.values(statuses).map((status) => status.tone)
    expect(tones).not.toContain('failed')
  })
})

describe('a failed run that reached its budget', () => {
  it('reads the same short reason the runs list gives', () => {
    const detail = {
      run: run({ state: 'failed', error: 'step a: the workflow budget cannot cover this step' }),
      steps: [],
      console: null,
    }
    expect(runFailure(detail as never).reason).toBe('It reached its budget.')
  })
})

describe('loop headers', () => {
  it('say once, and a plural only when it is one', () => {
    const detail = (max: number) =>
      diagramModel({
        goal: 'x',
        do: [{ again: { for: { max_iterations: max, do: [{ work: { agent: 'b' } }] } } }],
      } as never).nodes.find((node) => node.shape === 'group')?.detail
    expect(detail(1)).toBe('repeat once')
    expect(detail(3)).toBe('repeat up to 3 times')
  })
})

describe('compact card width', () => {
  it('leaves room for the longest word of the title', () => {
    expect(chipWidth('Summarize')).toBeGreaterThanOrEqual(92)
    expect(chipWidth('Summarize the quarterly report')).toBeLessThanOrEqual(160)
  })
})

describe('a service workflow', () => {
  const service = { ...SHOW, instance: true, owner_user_id: null } as unknown as WorkflowShow
  it('lets an admin who may start test runs replay a run', () => {
    const admin = { ...service, instance_operations: ['test_run'] } as WorkflowShow
    expect(mayOperate(admin, roleOf(admin, 'someone'), 'test_run')).toBe(true)
    const none = { ...service, instance_operations: [] } as unknown as WorkflowShow
    expect(mayOperate(none, roleOf(none, 'someone'), 'test_run')).toBe(false)
  })
})

describe('a free-text approval step', () => {
  const task = {
    id: 'wht_1',
    step: 'ok_intake',
    task: 'Is the intake fine?',
    task_parts: null,
    answer_schema: {
      type: 'object',
      properties: { answer: { type: 'string' } },
      required: ['answer'],
    },
    created_at: '2026-12-01T09:00:00Z',
    expires_at: null,
    test_run: false,
  } as unknown as WorkflowTask

  it('shows the note field open, with Approve and Reject beside it', () => {
    render(
      <TaskAnswerForm task={task} busy={false} problem={undefined} onAnswer={() => undefined} />,
    )
    expect(screen.getByLabelText('Note (optional)')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Reject' })).toBeInTheDocument()
    expect(screen.queryByText('Add a note')).toBeNull()
  })
})
