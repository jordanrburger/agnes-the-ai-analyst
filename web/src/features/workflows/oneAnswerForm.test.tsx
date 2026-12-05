import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'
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

const WAITING_APPROVAL = {
  'GET /api/workflow-runs/run-live': runWith({
    id: 'sr-notify',
    step_path: 'notify',
    state: 'waiting_for_approval',
    decision: { waiting: 'approval', detail: { approval_id: APPROVAL.id } },
    waits_for: { kind: 'approval', who: 'person', name: 'Tester', you: true },
  }),
  'GET /api/workflow-approvals': () => json({ data: [APPROVAL] }),
}

describe('A run that waits for the viewer', () => {
  it('opens the waiting step card on load with Approve once, and keeps it closed once closed', async () => {
    renderAt(RUN_PAGE, WAITING_APPROVAL)
    const card = await screen.findByRole('region', { name: 'Step card' })
    expect(await within(card).findByRole('button', { name: 'Approve' })).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Approve' })).toHaveLength(1)
    expect(screen.getAllByRole('button', { name: 'Reject' })).toHaveLength(1)
    fireEvent.click(within(card).getByRole('button', { name: 'Close' }))
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: 'Step card' })).not.toBeInTheDocument(),
    )
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(screen.queryByRole('region', { name: 'Step card' })).not.toBeInTheDocument()
    const steps = screen.getByRole('list', { name: 'Steps of this run' })
    fireEvent.click(within(steps).getByRole('button', { name: 'Approve or reject' }))
    const again = await screen.findByRole('region', { name: 'Step card' })
    expect(await within(again).findByRole('button', { name: 'Approve' })).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Approve' })).toHaveLength(1)
    fireEvent.click(within(again).getByRole('button', { name: 'Close' }))
    cleanup()
    renderAt(RUN_PAGE, WAITING_APPROVAL)
    expect(await screen.findByRole('list', { name: 'Steps of this run' })).toBeInTheDocument()
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(screen.queryByRole('region', { name: 'Step card' })).not.toBeInTheDocument()
  })

  it('keeps the direct way to decide for a waiting step of a nested workflow', async () => {
    renderAt(RUN_PAGE, {
      'GET /api/workflow-runs/run-live': runWith({
        id: 'sr-child-notify',
        run_id: 'run-child',
        step_path: 'notify',
        state: 'waiting_for_approval',
        decision: { waiting: 'approval', detail: { approval_id: 'ap-child' } },
        waits_for: { kind: 'approval', who: 'person', name: 'Tester', you: true },
      }),
    })
    const steps = await screen.findByRole('list', { name: 'Steps of this run' })
    expect(
      await within(steps).findByRole('link', { name: 'Decide on its own page' }),
    ).toHaveAttribute('href', '/workflow-approvals/ap-child')
    expect(
      within(steps).queryByRole('button', { name: 'Approve or reject' }),
    ).not.toBeInTheDocument()
  })

  it('opens a person step card on load with one answer form', async () => {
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
    const card = await screen.findByRole('region', { name: 'Step card' })
    expect(await within(card).findByRole('button', { name: 'Send answer' })).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Send answer' })).toHaveLength(1)
    const steps = screen.getByRole('list', { name: 'Steps of this run' })
    expect(within(steps).getByRole('button', { name: 'Answer' })).toBeInTheDocument()
  })
})
