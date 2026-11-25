import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SharingDecisionPanel } from './SharingDecisionPanel'
import { sharingEvent } from './sharingEvent'
import { Providers, currentApi, json, notification, stubApi, NOW } from './testSupport'

afterEach(() => vi.unstubAllGlobals())

describe('sharingEvent', () => {
  it.each([
    [
      'agent_share_decision',
      'Share with Sales Ops declined · Admin',
      'declined',
      'Admin declined sharing with Sales Ops',
    ],
    [
      'agent_share_decision',
      'Shared with Sales Ops',
      'approved',
      'Approved · Sales Ops can use it',
    ],
    [
      'agent_share_changed',
      'Shared with Marketing · Admin',
      'added',
      'Admin shared it with Marketing',
    ],
    [
      'agent_share_changed',
      'Removed from Customer Success · Admin',
      'removed',
      'Admin removed Customer Success',
    ],
  ])('%s %s', (kind, body, type, headline) => {
    expect(sharingEvent(kind, 'Agent', body)).toMatchObject({ type, headline })
  })
})

const DECLINED = notification({
  kind: 'agent_share_decision',
  title: 'Sales helper',
  body: 'Share with Sales Ops declined · Admin',
  url: '/agents?open=ag1',
  target_type: 'agent',
  target_id: 'ag1',
})

function mountPanel(
  item: ReturnType<typeof notification>,
  state: Record<string, unknown>,
  groups: unknown[] = [{ id: 'g_sales', name: 'Sales Ops', is_everyone: false }],
) {
  const calls = stubApi({
    'GET /api/sharing/agent/ag1': () =>
      json({
        resource_type: 'agent',
        resource_id: 'ag1',
        visibility: 'shared',
        group_ids: [],
        pending_group_ids: [],
        declined: [],
        ...state,
      }),
    'GET /api/sharing/groups': () => json(groups),
    'POST /api/sharing/agent/ag1/declines/seen': () => json({ acknowledged: 1 }),
  })
  const onOpenPage = vi.fn()
  render(
    <Providers>
      <SharingDecisionPanel
        api={currentApi()}
        item={item}
        agentId="ag1"
        kind={item.kind}
        now={NOW}
        onOpenPage={onOpenPage}
        onMarkRead={vi.fn()}
      />
    </Providers>,
  )
  return { calls, onOpenPage }
}

describe('SharingDecisionPanel', () => {
  it('shows the decline, its reason and that it still stands, and can dismiss it', async () => {
    const { calls } = mountPanel(DECLINED, {
      declined: [{ group_id: 'g_sales', note: 'Not before the audit.' }],
    })
    expect(
      screen.getByRole('heading', { name: 'Admin declined sharing with Sales Ops' }),
    ).toBeInTheDocument()
    expect(await screen.findByText('Not before the audit.')).toBeInTheDocument()
    expect(screen.getByText('Still declined')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Change sharing…' })).toHaveAttribute(
      'href',
      '/agents?open=ag1&share=1',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Got it' }))
    expect(
      calls.find((c) => c.method === 'POST' && c.path.endsWith('/declines/seen'))?.body,
    ).toEqual({ group_id: 'g_sales' })
  })

  it('says no reason was given and that the owner asked again', async () => {
    mountPanel(DECLINED, {
      declined: [{ group_id: 'g_sales', note: null }],
      pending_group_ids: ['g_sales'],
    })
    expect(await screen.findByText('No reason given')).toBeInTheDocument()
    expect(screen.getByText('You asked again · Waiting for approval')).toBeInTheDocument()
  })

  it('matches Everyone across its sentinel and carrier ids', async () => {
    mountPanel(
      notification({ ...DECLINED, body: 'Share with Everyone declined · Admin' }),
      {
        declined: [{ group_id: 'carrier-uuid', note: 'Too broad.' }],
        pending_group_ids: ['everyone'],
      },
      [{ id: 'everyone', name: 'Everyone (workspace)', is_everyone: true }],
    )
    expect(await screen.findByText('Too broad.')).toBeInTheDocument()
    expect(screen.getByText('You asked again · Waiting for approval')).toBeInTheDocument()
  })

  it('does not bind an unrelated decline to a notice whose group no longer exists', async () => {
    mountPanel(DECLINED, { declined: [{ group_id: 'g_fin', note: 'Finance reason.' }] }, [
      { id: 'g_fin', name: 'Finance', is_everyone: false },
    ])
    await screen.findByRole('link', { name: 'Change sharing…' })
    expect(screen.queryByText('Finance reason.')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Got it' })).toBeNull()
  })

  it('keeps a decline apart from another group shown by the same name', async () => {
    const { calls } = mountPanel(
      notification({ ...DECLINED, body: 'Share with Finance declined · Admin' }),
      { group_ids: ['g_custom'], declined: [{ group_id: 'g_okta', note: 'Not this one.' }] },
      [
        { id: 'g_custom', name: 'Finance', is_everyone: false, key: 'Finance' },
        { id: 'g_okta', name: 'Finance', is_everyone: false, key: 'okta:00g1' },
      ],
    )
    expect(await screen.findByText('Not this one.')).toBeInTheDocument()
    expect(screen.getByText('Still declined')).toBeInTheDocument()
    expect(screen.queryByText('Finance can use it now')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Got it' }))
    expect(
      calls.find((c) => c.method === 'POST' && c.path.endsWith('/declines/seen'))?.body,
    ).toEqual({ group_id: 'g_okta' })
  })

  it('has no Got it for an approval', async () => {
    mountPanel(notification({ ...DECLINED, body: 'Shared with Sales Ops' }), {
      group_ids: ['g_sales'],
    })
    expect(
      await screen.findByRole('heading', { name: 'Approved · Sales Ops can use it' }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Got it' })).toBeNull()
    expect(screen.getByRole('link', { name: 'Change sharing…' })).toBeInTheDocument()
  })
})
