import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { AgentsListApi } from '../agents-list/api'
import type { AgentIndexRow } from '../agents-list/model'
import type { ScheduleRow } from '../agent-schedules/types'
import { AboutTab, PRIVATE_CONVERSATIONS } from './AboutTab'

vi.mock('./api', () => ({ conversationApi: { instructions: async () => '' } }))

const OWNED = {
  id: 'a1',
  name: 'Close checker',
  slug: 'close-checker',
  status: 'ready',
  mine: true,
  editable: true,
  is_default: false,
  role: 'Checks the month-end close',
  counts: { schedules: 0, knowledge: 0, tools: 0 },
  ownership: {
    kind: 'mine',
    owner_name: null,
    owner_active: true,
    via_groups: [],
    via_everyone: false,
  },
  sharing: null,
} as unknown as AgentIndexRow

const sharing = (visibility: string, groups: string[], pending: string[] = []) => ({
  visibility,
  groups,
  pending,
  rejected: [],
  rejected_notes: {},
  approval_required: true,
})

const RECEIVED = {
  ...OWNED,
  mine: false,
  editable: false,
  ownership: {
    kind: 'shared',
    owner_name: 'Finn Okafor',
    owner_active: true,
    via_groups: ['Finance', 'Sales Ops'],
    via_everyone: false,
  },
} as unknown as AgentIndexRow

function mount(
  agent: AgentIndexRow,
  adminAdded: string[] = [],
  reach: object = { areas: [] },
  schedules: ScheduleRow[] = [],
  onManageSchedules?: () => void,
) {
  const client = {
    reach: vi.fn(async () => ({ agent_id: agent.id, ...reach })),
    adminAddedGroups: vi.fn(async () => adminAdded),
  } as unknown as AgentsListApi
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AboutTab
        agent={agent}
        client={client}
        schedules={schedules}
        onManageSchedules={onManageSchedules}
      />
    </QueryClientProvider>,
  )
  return {
    client,
    access: within(screen.getByRole('definition', { name: 'Sharing' })),
  }
}

const chips = (list: HTMLElement) =>
  within(list)
    .getAllByRole('listitem')
    .map((li) => li.textContent)

describe('AboutTab · Sharing', () => {
  it('says Private when the owner has not shared it', () => {
    const { access, client } = mount(OWNED)
    expect(access.getByText('Private')).toBeInTheDocument()
    expect(screen.queryByText(PRIVATE_CONVERSATIONS)).toBeNull()
    expect(client.adminAddedGroups).not.toHaveBeenCalled()
  })

  it('says Everyone when everyone can use it', () => {
    const { access } = mount({ ...OWNED, sharing: sharing('everyone', []) } as AgentIndexRow)
    expect(access.getByText('Everyone')).toBeInTheDocument()
    expect(access.queryByText('Private')).toBeNull()
    expect(screen.getByText(PRIVATE_CONVERSATIONS)).toBeInTheDocument()
  })

  it('says a declined group is declined and keeps the reason short with the full one on hover', () => {
    const reason = 'Everyone is too broad while it reads account-level usage.'
    const { access } = mount({
      ...OWNED,
      sharing: {
        ...sharing('shared', []),
        rejected: ['Everyone'],
        rejected_notes: { Everyone: reason },
      },
    } as AgentIndexRow)
    const declined = access.getByLabelText('Declined by an admin')
    expect(within(declined).getByText('Everyone')).toBeInTheDocument()
    expect(within(declined).getByText('· declined by an admin')).toBeInTheDocument()
    expect(access.getByText(`“${reason}”`)).toHaveAttribute('title', reason)
    expect(access.queryByText('Private')).toBeNull()
  })

  it('names the groups that can use it and the ones waiting for an admin', async () => {
    const { access } = mount({
      ...OWNED,
      sharing: sharing('shared', ['Finance', 'Sales Ops'], ['Security']),
    } as AgentIndexRow)
    expect(chips(access.getByRole('list', { name: 'Groups' }))).toEqual(['Finance', 'Sales Ops'])
    const waiting = access.getByLabelText('Waiting for approval')
    expect(within(waiting).getByText('Security')).toBeInTheDocument()
    expect(within(waiting).getByText('· waiting for approval')).toBeInTheDocument()
    expect(access.queryByText('Private')).toBeNull()
  })

  it('keeps the full name of a long group on hover', () => {
    const long = 'EMEA Revenue Operations and Commercial Excellence'
    const { access } = mount({ ...OWNED, sharing: sharing('shared', [long]) } as AgentIndexRow)
    expect(access.getByText(long).closest('.resource-chip')).toHaveAttribute('title', long)
  })

  it('shows groups an admin added apart from the ones the owner shared', async () => {
    const { access } = mount(
      { ...OWNED, sharing: sharing('shared', ['Finance', 'Sales Ops']) } as AgentIndexRow,
      ['Sales Ops'],
    )
    const added = await access.findByRole('list', { name: 'Added by an admin' })
    expect(chips(added)).toEqual(['Sales Ops'])
    expect(chips(access.getByRole('list', { name: 'Groups' }))).toEqual(['Finance'])
  })

  it('tells a recipient which groups give them access and whose agent it is', () => {
    const { access, client } = mount(RECEIVED)
    expect(access.getByText('Shared with you via')).toBeInTheDocument()
    expect(chips(access.getByRole('list', { name: 'Groups' }))).toEqual(['Finance', 'Sales Ops'])
    expect(screen.getByText(PRIVATE_CONVERSATIONS)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Share…' })).toBeNull()
    expect(client.adminAddedGroups).not.toHaveBeenCalled()
    expect(screen.getByText('Finn Okafor')).toBeInTheDocument()
  })

  it('tells a recipient when it is shared with everyone', () => {
    const { access } = mount({
      ...RECEIVED,
      ownership: { ...RECEIVED.ownership, via_groups: [], via_everyone: true },
    } as AgentIndexRow)
    expect(access.getByText('Shared with everyone')).toBeInTheDocument()
    expect(access.queryByRole('list', { name: 'Groups' })).toBeNull()
  })
})

describe('AboutTab · layout', () => {
  it('leads with what it does, then the facts, then Edit agent', () => {
    mount(OWNED)
    expect(screen.queryByText('What it does')).toBeNull()
    expect(screen.getByText('Checks the month-end close').tagName).toBe('P')
    expect(screen.getByRole('definition', { name: 'Owner' })).toHaveTextContent('You')
    expect(screen.getByRole('definition', { name: 'Schedules' })).toHaveTextContent('None')
    expect(screen.getByRole('link', { name: 'Edit agent' })).toHaveAttribute(
      'href',
      '/agents/build?open=a1',
    )
    expect(screen.queryByRole('heading', { name: 'About' })).toBeNull()
  })

  it('lists one schedule per line and goes to them on Manage', async () => {
    const manage = vi.fn()
    const at = (id: string, label: string, enabled = true) =>
      ({ id, name: id, schedule: 'x', schedule_label: label, enabled }) as unknown as ScheduleRow
    mount(
      OWNED,
      [],
      { areas: [] },
      [at('a', 'Weekdays at 7:30'), at('b', 'Fridays at 9:00', false)],
      manage,
    )
    const lines = within(screen.getByRole('definition', { name: 'Schedules' })).getAllByRole(
      'listitem',
    )
    expect(lines.map((l) => l.textContent)).toEqual([
      'Weekdays at 7:30',
      'Fridays at 9:00 · paused',
    ])
    await userEvent.click(screen.getByRole('button', { name: 'Manage' }))
    expect(manage).toHaveBeenCalled()
  })

  it('names the owner for a recipient and leaves out schedules and Edit agent', () => {
    mount(RECEIVED)
    expect(screen.getByText('Finn Okafor')).toBeInTheDocument()
    expect(screen.queryByText('Schedules')).toBeNull()
    expect(screen.queryByRole('link', { name: 'Edit agent' })).toBeNull()
  })
})

describe('AboutTab · Works with', () => {
  it('lists data a recipient cannot see by count and data that is gone as no longer available', async () => {
    mount(RECEIVED, [], {
      areas: [
        {
          area: 'data',
          open_ended: false,
          items: [],
          hidden_count: 1,
          hidden_label: '1 data package you can’t see',
          hidden: [{ type: 'data_package', count: 1, label: '1 data package you can’t see' }],
        },
      ],
      missing: 1,
    })
    const works = within(await screen.findByRole('definition', { name: 'Works with' }))
    expect(works.getByText('1 data package you can’t see')).toBeInTheDocument()
    expect(works.getByText('1 attached item no longer available')).toBeInTheDocument()
  })

  it('shows data that is gone even when nothing else is attached', async () => {
    mount(OWNED, [], { areas: [], missing: 2 })
    const works = within(await screen.findByRole('definition', { name: 'Works with' }))
    expect(works.getByText('2 attached items no longer available')).toBeInTheDocument()
  })

  it('says in words what is wrong with a connection', async () => {
    mount(OWNED, [], {
      areas: [
        {
          area: 'connections',
          open_ended: false,
          items: [{ type: 'connection', id: 'notion', name: 'Notion', state: 'expired' }],
          hidden_count: 0,
        },
      ],
    })
    const works = within(await screen.findByRole('definition', { name: 'Works with' }))
    expect(works.getByText('Notion')).toBeInTheDocument()
    expect(works.getByText('· sign-in expired')).toBeInTheDocument()
  })
})
