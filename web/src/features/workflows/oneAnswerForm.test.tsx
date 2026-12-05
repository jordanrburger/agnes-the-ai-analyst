import { fireEvent, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { FlowSelectedCard } from '../../patterns/FlowDiagram'
import { APPROVAL, DEFINITION_V2, RUN_LIVE, RUN_LIVE_DETAIL, WF_ID } from './testing/fixtures'
import { json, renderAt, stubFetch } from './testing/harness'

vi.mock('../../patterns/FlowDiagram', () => ({
  FlowDiagram: ({ selectedCard }: { selectedCard?: FlowSelectedCard }) =>
    selectedCard ? <section aria-label="Step card">{selectedCard.render()}</section> : null,
}))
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
const CONSOLE = { definition: DEFINITION_V2, definition_version: 2 }

function runWith(step: Record<string, unknown>) {
  return () =>
    json({ ...RUN_LIVE_DETAIL, console: CONSOLE, invocations: [], steps: [{ ...STEP, ...step }] })
}

const TASK = {
  id: 'wht-1',
  artifact_id: WF_ID,
  run_id: RUN_LIVE.id,
  step: 'notify',
  task: 'Is the alert right?',
  answer_schema: {
    type: 'object',
    properties: { note: { type: 'string' } },
    required: ['note'],
  },
  test_run: false,
  expires_at: '2030-01-01T00:00:00Z',
  created_at: '2029-12-30T00:00:00Z',
}

describe('A run that waits for the viewer', () => {
  it('shows Approve once, in the step card, whichever way the viewer opens it', async () => {
    renderAt(RUN_PAGE, {
      'GET /api/workflow-runs/run-live': runWith({
        id: 'sr-notify',
        step_path: 'notify',
        state: 'waiting_for_approval',
        decision: { waiting: 'approval', detail: { approval_id: APPROVAL.id } },
        waits_for: { kind: 'approval', who: 'person', name: 'Tester', you: true },
      }),
      'GET /api/workflow-approvals': () => json({ data: [APPROVAL] }),
    })
    const steps = await screen.findByRole('list', { name: 'Steps of this run' })
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
    fireEvent.click(within(steps).getByRole('button', { name: 'Open the step' }))
    const card = await screen.findByRole('region', { name: 'Step card' })
    expect(await within(card).findByRole('button', { name: 'Approve' })).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Approve' })).toHaveLength(1)
    expect(screen.getAllByRole('button', { name: 'Reject' })).toHaveLength(1)
  })

  it('shows one answer form for a person step, in the step card', async () => {
    renderAt(RUN_PAGE, {
      'GET /api/workflow-runs/run-live': runWith({
        id: 'sr-notify',
        step_path: 'notify',
        state: 'running',
        decision: { waiting: 'human', detail: { task_id: 'wht-1' } },
        waits_for: { kind: 'question', who: 'person', name: 'Tester', you: true },
      }),
      'GET /api/workflow-tasks': () => json({ data: [TASK] }),
    })
    const steps = await screen.findByRole('list', { name: 'Steps of this run' })
    expect(screen.queryByRole('button', { name: 'Send answer' })).not.toBeInTheDocument()
    fireEvent.click(within(steps).getByRole('button', { name: 'Answer in the diagram' }))
    const card = await screen.findByRole('region', { name: 'Step card' })
    expect(await within(card).findByRole('button', { name: 'Send answer' })).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Send answer' })).toHaveLength(1)
  })
})
