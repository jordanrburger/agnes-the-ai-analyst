import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { TextInput } from '@keboola/design'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { StepEdit } from './editor/DiagramEditor'
import { StepCard, type StepCardProps } from './StepCard'
import type { AgentRunRef, RunStep } from './types'

const STEP = {
  id: 'sr-1',
  run_id: 'run-1',
  step_path: 'triage',
  branch: '',
  iteration: 0,
  state: 'succeeded',
  attempts: 1,
  max_attempts: 3,
  decision: null,
  output: { headline: 'Three invoices are overdue' },
  started_at: '2026-10-27T08:00:02Z',
  finished_at: '2026-10-27T08:01:02Z',
} as unknown as RunStep

const AGENT: AgentRunRef = {
  agent_id: 'ag-1',
  agent_name: 'Invoice reader',
  agent_run_id: 'arun-1',
  agent_slug: 'invoice-reader',
}

function EditableCard() {
  const [value, setValue] = useState('Read the invoices')
  const edit: StepEdit = {
    ready: true,
    newest: 5,
    has: () => true,
    fields: () => (
      <TextInput
        aria-label="Task"
        value={value}
        onChange={(event) => setValue(event.target.value)}
      />
    ),
    watch: () => {},
    dirty: value !== 'Read the invoices',
    blocked: null,
    saving: false,
    savedVersion: null,
    savedStep: null,
    activator: 'you',
    save: () => {},
    cancel: () => setValue('Read the invoices'),
    discardNow: () => {},
  }
  return (
    <StepCard
      api={createApiClient('csrf', 'http://localhost')}
      workflowId="wf-1"
      runId="run-1"
      title="Triage"
      status={{ tone: 'stopped', label: 'Finished' }}
      steps={[STEP]}
      sentBack={false}
      finished
      from={[]}
      to={[]}
      does={undefined}
      origins={[]}
      stepKey="triage"
      edit={edit}
      runVersion={4}
      onOpenTranscript={vi.fn()}
    />
  )
}

function renderCard(extra: Partial<StepCardProps> = {}) {
  const props: StepCardProps = {
    api: createApiClient('csrf', 'http://localhost'),
    workflowId: 'wf-1',
    runId: 'run-1',
    title: 'Triage',
    kindLabel: 'Agent',
    status: { tone: 'stopped', label: 'Finished' },
    steps: [STEP],
    sentBack: false,
    finished: true,
    from: [{ title: 'Starts' }],
    to: [{ title: 'Send summary' }],
    does: undefined,
    origins: [],
    onOpenTranscript: vi.fn(),
    ...extra,
  }
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <StepCard {...props} />
    </QueryClientProvider>,
  )
}

describe('StepCard', () => {
  it('shows what the step produced and where it sits', () => {
    renderCard()
    expect(screen.getByText('Three invoices are overdue')).toBeTruthy()
    expect(screen.getByText('Starts')).toBeTruthy()
    expect(screen.getByText('Send summary')).toBeTruthy()
    expect(screen.getByText(/attempt 1 of 3/)).toBeTruthy()
  })

  it('offers Activity only for a step that has an agent run', () => {
    const { unmount } = renderCard()
    expect(screen.queryByRole('tab', { name: 'Activity' })).toBeNull()
    expect(screen.getByRole('tab', { name: 'Step settings' })).toBeTruthy()
    unmount()
    renderCard({ agent: AGENT })
    expect(screen.getByRole('tab', { name: 'Activity' })).toBeTruthy()
    expect(screen.getByText('Invoice reader')).toBeTruthy()
  })

  it('offers Save and Cancel in Step settings only after a field changed, and Cancel restores it', async () => {
    const user = userEvent.setup()
    render(
      <QueryClientProvider client={new QueryClient()}>
        <EditableCard />
      </QueryClientProvider>,
    )
    await user.click(screen.getByRole('tab', { name: 'Step settings' }))
    expect(screen.queryByRole('button', { name: 'Save as a new version' })).toBeNull()
    const field = screen.getByLabelText('Task') as HTMLInputElement
    await user.type(field, ' today')
    expect(screen.getByRole('button', { name: 'Save as a new version' })).toBeTruthy()
    expect(screen.getByText(/This run keeps version 4/)).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(field.value).toBe('Read the invoices')
    expect(screen.queryByRole('button', { name: 'Save as a new version' })).toBeNull()
  })
})
