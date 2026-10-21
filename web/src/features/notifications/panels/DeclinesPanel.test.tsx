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

  it('dismisses the decline it shows', async () => {
    const calls = mount([
      {
        group_id: 'g_sales',
        group_name: 'Sales Ops',
        decided_by_name: 'Kristina',
        decided_at: '2026-10-09T10:00:00Z',
        note: 'Not before the audit.',
      },
    ])
    await userEvent.click(await screen.findByRole('button', { name: 'Got it' }))
    expect(
      calls.find((c) => c.method === 'POST' && c.path.endsWith('/declines/seen'))?.body,
    ).toEqual({ group_id: 'g_sales' })
  })

  it('shows a handled decline as a record, without actions', async () => {
    const calls = stubApi({})
    render(
      <Providers>
        <DeclinesPanel
          api={currentApi()}
          item={{
            ...ITEM,
            resolved_at: '2026-10-09T11:00:00Z',
            resolution: 'No declines left to act on',
          }}
          agentId="ag1"
          now={NOW}
          onOpenPage={vi.fn()}
          onMarkRead={vi.fn()}
        />
      </Providers>,
    )
    expect(await screen.findByText('Handled: No declines left to act on')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Got it' })).not.toBeInTheDocument()
    expect(screen.queryByText('Change sharing…')).not.toBeInTheDocument()
    expect(calls).toHaveLength(0)
  })
})
