import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ShareRequestPanel } from './ShareRequestPanel'
import { Providers, currentApi, json, notification, stubApi } from './testSupport'
import { InRouter } from '../../../test-router'

afterEach(() => vi.unstubAllGlobals())

const ITEM = notification({
  kind: 'admin_queue',
  title: 'Campaign brief writer',
  body: 'Share with Finance? · Olga Petrova',
  url: '/admin/agents/requests#request-r1',
  target_type: 'agent_share_requests',
  target_id: 'r1',
  needs_you: true,
})

const ROW = {
  id: 'a1',
  name: 'Campaign brief writer',
  slug: 'a1',
  role: 'Turns a campaign idea into a brief.',
  status: 'ready',
  is_default: false,
  owner_id: 'u1',
  owner_email: 'olga@example.com',
  owner_name: 'Olga Petrova',
  owner_state: 'active',
  reach: {
    kind: 'narrowed',
    knowledge: 0,
    plugins: 0,
    knowledge_names: [],
    plugin_names: [],
    packages: 0,
    collections: 0,
    memory_domains: 0,
    skills: 0,
    connections: 0,
    tables_mode: 'selected',
    plugins_mode: 'selected',
    connections_mode: 'selected',
    memory_mode: 'selected',
  },
  pending_shares: [
    {
      request_id: 'r1',
      group_id: 'g1',
      group: 'Finance',
      requested_by_email: 'olga@example.com',
      requested_by_owner: true,
      is_everyone: false,
      member_count: 3,
      created_at: '2026-10-08T11:00:00Z',
      severity: 'low',
      severity_reasons: [],
      new_count: 0,
      total_count: 0,
      memory_count: 0,
    },
  ],
  shares: [],
  shares_known: true,
  live_tokens: 0,
  tokens_known: true,
  updated_at: null,
}

function mountPanel(rows: unknown[], extra: Record<string, () => Response> = {}) {
  const calls = stubApi({
    'GET /api/admin/agents': () => json({ rows, pending_total: rows.length }),
    'GET /api/admin/agents/a1/sharing-history': () => json({ events: [] }),
    'GET /api/admin/agents/a1/share-preview': () => json({ detail: 'x' }, 500),
    'GET /api/admin/share-requests': () => json({ data: [], total: 0, limit: 100, skip: 0 }),
    ...extra,
  })
  const onLeave = vi.fn()
  render(
    <InRouter>
      <Providers>
        <ShareRequestPanel api={currentApi()} item={ITEM} requestId="r1" onLeave={onLeave} />
      </Providers>
    </InRouter>,
  )
  return { calls, onLeave }
}

describe('ShareRequestPanel', () => {
  it('shows the review in the pane with Decline and Approve and no drawer', async () => {
    mountPanel([ROW])
    expect(await screen.findByRole('button', { name: 'Approve…' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Decline…' })).toBeInTheDocument()
    expect(screen.getByText(/wants to share it with/)).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Close' })).toBeNull()
  })

  it('says so when the request is no longer waiting', async () => {
    mountPanel([])
    expect(
      await screen.findByText('This request is no longer waiting for you.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve…' })).toBeNull()
  })

  it('shows a compact decided state after a decision', async () => {
    const { calls } = mountPanel([ROW], {
      'PATCH /api/admin/share-requests/r1': () => json({}),
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Decline…' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Decline' }))
    expect(await screen.findByTestId('share-decided')).toHaveTextContent(
      'Declined · Finance does not get Campaign brief writer',
    )
    expect(calls.some((c) => c.method === 'PATCH' && c.path.endsWith('/r1'))).toBe(true)
  })
})
