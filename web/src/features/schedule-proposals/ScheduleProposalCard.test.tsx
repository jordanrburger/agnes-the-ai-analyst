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

const row = (status: string, extra: Partial<ScheduleProposal> = {}): ScheduleProposal => ({
  id: 'p1',
  agent_id: 'a1',
  agent_name: 'Reporter',
  action: 'create',
  name: 'Daily report',
  schedule: 'daily 09:00',
  schedule_label: 'Every day at 09:00',
  timezone: 'Europe/Prague',
  prompt: 'Summarise yesterday',
  status,
  schedule_id: status === 'applied' ? 's1' : null,
  changed_fields: [],
  tools: [],
  tools_granted: [],
  stale: false,
  applied_in_turn: false,
  undoable: false,
  created_at: '2026-10-29T08:00:00Z',
  expires_at: '2026-10-30T08:00:00Z',
  next_runs: [],
  ...extra,
})

const terms = (schedule: string, label: string) => ({
  name: 'Daily report',
  schedule,
  schedule_label: label,
  timezone: 'Europe/Prague',
  prompt: 'Summarise yesterday',
  enabled: true,
})

const renderCard = (status: string, extra: Partial<ScheduleProposal> = {}) => {
  let current = row(status, extra)
  const confirm = vi.fn(async () => {
    current = row('applied', extra)
    return { proposal: current, schedule: null, applied: true }
  })
  const undo = vi.fn(async () => {
    current = row('undone', { ...extra, undoable: false })
    return { proposal: current, schedule: null, undone: true }
  })
  const client = {
    detail: async () => current,
    confirm,
    decline: vi.fn(),
    undo,
  } as unknown as ScheduleProposalsClient
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ScheduleProposalCard client={client} proposalId="p1" confirmUrl={null} />
    </QueryClientProvider>,
  )
  return { confirm, undo }
}

describe('scheduleProposalOf', () => {
  it('reads the proposal id when the card is on', () => {
    const out = { status: 'proposed', proposal_id: 'p1', confirm_in_chat: true, confirm_url: null }
    expect(scheduleProposalOf(part(out))).toEqual({ id: 'p1', confirmUrl: null })
  })

  it('reads a change applied at once', () => {
    const out = { status: 'applied', proposal_id: 'p1', confirm_in_chat: true, confirm_url: null }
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
    fireEvent.click(screen.getAllByRole('button').at(-1) as HTMLElement)
    await waitFor(() => expect(confirm).toHaveBeenCalledWith('p1'))
    fireEvent.click(await screen.findByRole('button', { expanded: false }))
    expect(screen.getByRole('link').getAttribute('href')).toContain('schedule=s1')
  })

  it('shows what changes and applies it with the action button', async () => {
    const { confirm } = renderCard('pending', {
      action: 'update',
      target_schedule_id: 's1',
      schedule: 'daily 08:16',
      schedule_label: 'Every day at 08:16',
      changed_fields: ['schedule'],
      before: terms('daily 09:00', 'Every day at 09:00'),
      after: terms('daily 08:16', 'Every day at 08:16'),
    })
    await screen.findByRole('img', { name: /^New: .* at 8:16/ })
    expect(screen.getByRole('img', { name: /^Now: .* at 9:00/ })).toBeTruthy()
    fireEvent.click(screen.getAllByRole('button').at(-1) as HTMLElement)
    await waitFor(() => expect(confirm).toHaveBeenCalled())
  })

  it('says a data app grant adds rows to that app, apart from the tools', async () => {
    renderCard('pending', {
      tools: [
        {
          key: 'agnes:data_app_table_append',
          name: 'data_app_table_append',
          source: 'Agnes',
          mutating: true,
          standing: false,
          implied: false,
        },
        {
          key: 'app_append:app1',
          name: 'sales-board',
          source: 'Data app',
          mutating: true,
          standing: false,
          implied: false,
        },
      ],
    })
    expect(
      await screen.findByText('Can change data with Agnes: data_app_table_append'),
    ).toBeTruthy()
    expect(screen.getByText('Can add rows to the tables of sales-board')).toBeTruthy()
  })

  it('names each blocked tool and its remedy when confirming is refused', async () => {
    const { toast } = await import('../../patterns/toast')
    const client = {
      detail: async () => row('pending'),
      confirm: vi.fn(async () => {
        throw {
          detail: {
            code: 'schedule_tools_blocked',
            message: 'Nothing was applied.',
            tools: [
              {
                name: 'list_events',
                source: 'Calendar',
                message: 'You are not signed in.',
                remedy: 'Connect Calendar.',
              },
            ],
          },
        }
      }),
      decline: vi.fn(),
      undo: vi.fn(),
    } as unknown as ScheduleProposalsClient
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ScheduleProposalCard client={client} proposalId="p1" confirmUrl={null} />
      </QueryClientProvider>,
    )
    await screen.findByText('Daily report')
    fireEvent.click(screen.getAllByRole('button').at(-1) as HTMLElement)
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        expect.stringMatching(/list_events[\s\S]*Connect Calendar/),
      ),
    )
  })

  it('offers nothing to press when the schedule changed since the proposal', async () => {
    renderCard('pending', {
      action: 'pause',
      target_schedule_id: 's1',
      stale: true,
      before: terms('daily 09:00', 'Every day at 09:00'),
    })
    await screen.findAllByText('Daily report')
    expect(screen.queryAllByRole('button')).toHaveLength(0)
  })

  it('shows a schedule created at once and undoes it', async () => {
    const out = { status: 'applied', proposal_id: 'p1', confirm_in_chat: true, confirm_url: null }
    expect(scheduleProposalOf(part(out))?.id).toBe('p1')
    const { undo, confirm } = renderCard('applied', { applied_in_turn: true, undoable: true })
    fireEvent.click(await screen.findByRole('button', { expanded: false }))
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(undo).toHaveBeenCalledWith('p1'))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull())
    expect(confirm).not.toHaveBeenCalled()
  })

  it('offers nothing to press once declined', async () => {
    renderCard('declined')
    fireEvent.click(await screen.findByRole('button', { expanded: false }))
    await screen.findByText('Daily report')
    expect(screen.queryAllByRole('button')).toHaveLength(1)
    expect(screen.queryByRole('link')).toBeNull()
  })
})
