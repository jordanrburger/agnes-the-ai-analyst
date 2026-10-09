import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DeclinesPanel } from './DeclinesPanel'
import { panelFor } from './panelFor'
import { Providers, currentApi, json, notification, stubApi } from './testSupport'

afterEach(() => vi.unstubAllGlobals())

const NOW = new Date('2026-10-09T12:00:00Z')

const ITEM = notification({
  kind: 'agent_share_declined',
  title: 'Sales helper',
  body: 'Share with Sales Ops declined · Admin',
  url: '/agents?open=ag1&share=1',
  target_type: 'agent',
  target_id: 'ag1',
})

function mount(declined: unknown[]) {
  const calls = stubApi({
    'GET /api/sharing/agent/ag1': () =>
      json({
        resource_type: 'agent',
        resource_id: 'ag1',
        visibility: 'private',
        group_ids: [],
        pending_group_ids: [],
        declined,
      }),
    'POST /api/sharing/agent/ag1/declines/seen': () => json({ acknowledged: 1 }),
  })
  render(
    <Providers>
      <DeclinesPanel
        api={currentApi()}
        item={ITEM}
        agentId="ag1"
        now={NOW}
        onOpenPage={vi.fn()}
        onMarkRead={vi.fn()}
      />
    </Providers>,
  )
  return calls
}

describe('DeclinesPanel', () => {
  it('is the pane for the declined kind', () => {
    expect(panelFor(ITEM)).toEqual({ name: 'declines', agentId: 'ag1' })
  })

  it('shows one decline with who, its reason and Dismiss', async () => {
    const calls = mount([
      {
        group_id: 'g_sales',
        group_name: 'Sales Ops',
        decided_by_name: 'Kristina',
        decided_at: '2026-10-09T10:00:00Z',
        note: 'Not before the audit.',
      },
    ])
    expect(
      await screen.findByRole('heading', { name: 'Kristina declined sharing with Sales Ops' }),
    ).toBeInTheDocument()
    expect(screen.getByText('Not before the audit.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Change sharing…' })).toHaveAttribute(
      'href',
      '/agents?open=ag1&share=1',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(
      calls.find((c) => c.method === 'POST' && c.path.endsWith('/declines/seen'))?.body,
    ).toEqual({ group_id: 'g_sales' })
  })

  it('lists every declined group for the agent, each with its own Dismiss', async () => {
    mount([
      { group_id: 'g_legal', group_name: 'Legal', decided_by_name: 'Admin', note: null },
      {
        group_id: 'everyone',
        group_name: 'Everyone',
        decided_by_name: 'Admin',
        note: 'Too broad.',
      },
    ])
    expect(
      await screen.findByRole('heading', { name: 'Sharing declined for 2 groups' }),
    ).toBeInTheDocument()
    expect(await screen.findByText('Legal')).toBeInTheDocument()
    expect(screen.getByText('Everyone')).toBeInTheDocument()
    expect(screen.getByText('No reason given.')).toBeInTheDocument()
    expect(screen.getByText('Too broad.')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Dismiss' })).toHaveLength(2)
  })

  it('says so when the declines cannot be loaded', async () => {
    stubApi({ 'GET /api/sharing/agent/ag1': () => json({ detail: 'boom' }, 500) })
    render(
      <Providers>
        <DeclinesPanel
          api={currentApi()}
          item={ITEM}
          agentId="ag1"
          now={NOW}
          onOpenPage={vi.fn()}
          onMarkRead={vi.fn()}
        />
      </Providers>,
    )
    expect(
      await screen.findByText('Couldn’t load the declines. Open Share to see them.'),
    ).toBeInTheDocument()
  })

  it('says there is nothing left once the owner acted', async () => {
    mount([])
    expect(
      await screen.findByText('Nothing left to act on. You asked again or dismissed it.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Dismiss' })).toBeNull()
  })
})
