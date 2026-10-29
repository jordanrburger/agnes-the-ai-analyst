import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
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
  const client = { detail: async () => row(status) } as unknown as ScheduleProposalsClient
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <ScheduleProposalCard client={client} proposalId="p1" confirmUrl={null} />
    </QueryClientProvider>,
  )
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
  it('shows both buttons while pending', async () => {
    renderCard('pending')
    expect(await screen.findByRole('button', { name: 'Create schedule' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Decline' })).toBeTruthy()
    expect(screen.getByText('Summarise yesterday')).toBeTruthy()
  })

  it('links to the schedule once created and offers no buttons', async () => {
    renderCard('created')
    const link = await screen.findByRole('link', { name: 'Open the schedule' })
    expect(link.getAttribute('href')).toContain('schedule=s1')
    expect(screen.queryByRole('button', { name: 'Create schedule' })).toBeNull()
  })
})
