import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { PassedBetweenSteps } from './PassedBetweenSteps'
import type { Pass } from './passes'
import { APPROVAL, WF_ID } from './testing/fixtures'
import type { RunStep } from './types'

afterEach(() => vi.unstubAllGlobals())

function waiting(you: boolean): { rows: Pass[]; steps: RunStep[] } {
  const step: RunStep = {
    id: 'sr-notify',
    run_id: 'run-live',
    step_path: 'notify',
    branch: '',
    iteration: 0,
    state: 'waiting_for_approval',
    attempts: 1,
    max_attempts: 1,
    decision: { waiting: 'approval', detail: { approval_id: APPROVAL.id } },
    output: null,
    started_at: '2026-10-27T08:00:02Z',
    finished_at: null,
    waits_for: { kind: 'approval', who: 'person', name: 'Dana Doe', you },
  }
  const row: Pass = {
    id: 'p1',
    edges: [0],
    from: { nodeId: 'a', title: 'Read', who: 'Reviewer', step: null },
    to: { nodeId: 'b', title: 'Notify', who: 'Agnes', step },
    what: 'text',
    at: step.started_at,
    state: { tone: 'needs-you', label: 'Needs you' },
  }
  return { rows: [row], steps: [step] }
}

function show(you: boolean, onShow: (nodeId: string) => void = () => {}) {
  vi.stubGlobal('fetch', async () => Response.json({ data: [APPROVAL] }))
  const { rows, steps } = waiting(you)
  render(
    <QueryClientProvider client={new QueryClient()}>
      <PassedBetweenSteps
        api={createApiClient('csrf', 'http://localhost')}
        workflowId={WF_ID}
        rootId="run-live"
        rows={rows}
        steps={steps}
        titles={new Map()}
        picked={undefined}
        onPick={() => {}}
        onShow={onShow}
      />
    </QueryClientProvider>,
  )
}

describe('PassedBetweenSteps', () => {
  it('opens the waiting step card instead of deciding in the row', async () => {
    const onShow = vi.fn()
    show(true, onShow)
    ;(await screen.findByRole('button', { name: 'Approve or reject' })).click()
    expect(onShow).toHaveBeenCalledWith('b', 'sr-notify')
    expect(screen.getAllByRole('button', { name: 'Approve or reject' })).toHaveLength(1)
    expect(screen.queryByRole('button', { name: 'Show in diagram' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reject' })).not.toBeInTheDocument()
  })

  it('shows someone else the row read-only with whom it waits for', async () => {
    show(false)
    expect(await screen.findByText(/Waits for Dana Doe to approve/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reject' })).not.toBeInTheDocument()
  })
})
