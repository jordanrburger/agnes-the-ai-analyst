import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { scheduleProposalOf } from '../chat/scheduleProposalResult'
import type { ToolPart } from '../chat/model'
import { ScheduleProposalCard } from './ScheduleProposalCard'
import type { ScheduleProposal, ScheduleProposalsClient } from './api'

vi.mock('../../patterns/toast', async (original) => ({
  ...(await original<typeof import('../../patterns/toast')>()),
  toast: { success: vi.fn(), error: vi.fn() },
}))

const part = (result: unknown): ToolPart => ({
  type: 'tool',
  tool: 'mcp__agnes__agent_schedule_propose',
  tool_use_id: 't1',
  state: 'output-available',
  args: {},
  result: result as ToolPart['result'],
})

const row = (status: string): ScheduleProposal => ({
  id: 'p1',
  agent_id: 'a1',
  agent_name: 'Reporter',
  name: 'Daily report',
  schedule: 'daily 09:00',
  schedule_label: 'Every day at 09:00',
  timezone: 'Europe/Prague',
  prompt: 'Summarise yesterday',
  status,
  schedule_id: status === 'created' ? 's1' : null,
  created_at: '2026-10-29T08:00:00Z',
  expires_at: '2026-10-30T08:00:00Z',
  next_runs: [],
})

const renderCard = (status: string) => {
  let current = row(status)
  const confirm = vi.fn(async () => {
    current = row('created')
    return { proposal: current, schedule: null, created: true }
  })
  const client = {
    detail: async () => current,
    confirm,
    decline: vi.fn(),
  } as unknown as ScheduleProposalsClient
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ScheduleProposalCard client={client} proposalId="p1" confirmUrl={null} />
    </QueryClientProvider>,
  )
  return { confirm }
}

describe('scheduleProposalOf', () => {
  it('reads the proposal id when the card is on', () => {
    const out = { status: 'proposed', proposal_id: 'p1', confirm_in_chat: true, confirm_url: null }
    expect(scheduleProposalOf(part(out))).toEqual({ id: 'p1', confirmUrl: null })
  })

  it('ignores a result without confirm_in_chat', () => {
    expect(scheduleProposalOf(part({ status: 'proposed', proposal_id: 'p1' }))).toBeNull()
    expect(
      scheduleProposalOf(part({ status: 'proposed', proposal_id: 'p1', confirm_in_chat: false })),
    ).toBeNull()
  })
})

describe('ScheduleProposalCard', () => {
  it('creates the schedule from the card and then links to it', async () => {
    const { confirm } = renderCard('pending')
    await screen.findByText('Daily report')
    const [create] = screen.getAllByRole('button')
    fireEvent.click(create)
    await waitFor(() => expect(confirm).toHaveBeenCalledWith('p1'))
    await waitFor(() => expect(screen.queryAllByRole('button')).toHaveLength(0))
    expect(screen.getByRole('link').getAttribute('href')).toContain('schedule=s1')
  })

  it('offers nothing to press once declined', async () => {
    renderCard('declined')
    await screen.findByText('Daily report')
    expect(screen.queryAllByRole('button')).toHaveLength(0)
    expect(screen.queryByRole('link')).toBeNull()
  })
})
