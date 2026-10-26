import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const handlers = new Map<string, () => Response>()

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    return handler ? handler() : json({ detail: `unhandled ${url.pathname}` }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

const ENTRY = {
  date_basis: 'release_date',
  kind: 'new',
  status: 'available',
  audience: 'everyone',
  requires: null,
  action: null,
  page_slug: 'agents',
  anchor: 'can-do',
  href: '/features/agents#can-do',
  theme: 'p05',
}

const NEWS = {
  edition: {
    coverage_start: '2026-08-01',
    reviewed_through_date: '2026-10-09',
    reviewed_through_commit: 'abc',
    generated_at: '2026-10-09T00:00:00Z',
  },
  themes: [
    { id: 'p05', title: 'Agents that work for you', slug: 'agents' },
    { id: 'p10', title: 'Governance, privacy and cost', slug: 'governance' },
  ],
  entries: [
    {
      ...ENTRY,
      id: 'a',
      date: '2026-10-08',
      importance: 'major',
      title: 'Call an agent by voice',
      summary: 'Talk to an agent.',
    },
    {
      ...ENTRY,
      id: 'b',
      date: '2026-09-02',
      importance: 'normal',
      title: 'Stop a run',
      summary: 'Cancel a run.',
    },
    {
      ...ENTRY,
      id: 'c',
      date: '2026-08-04',
      importance: 'normal',
      theme: 'p10',
      page_slug: 'governance',
      title: 'Chat asks before risky commands',
      summary: 'Approvals.',
      action: 'Review your approval settings.',
    },
  ],
}

function mount(entry: string) {
  handlers.set('GET /api/agnes-features/news', () => json(NEWS))
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme', brand: 'Acme', brand_short: 'Acme' },
    route: '/features/whats-new',
    routes: [{ path: '/features/whats-new', spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('What is new timeline', () => {
  it('groups every period by theme and calls out what needs action', async () => {
    mount('/features/whats-new?range=all')
    await screen.findByText('Call an agent by voice')
    expect(screen.getByText('Agents that work for you')).toBeInTheDocument()
    expect(screen.getByText('Governance, privacy and cost')).toBeInTheDocument()
    expect(screen.getByText('Action needed')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Formal changelog' })).toHaveAttribute(
      'href',
      '/whats-new',
    )
  })

  it('keeps a custom range and a theme from the address, and says when it leaves the edition', async () => {
    mount('/features/whats-new?from=2026-09-01&to=2026-10-31&theme=p05')
    await screen.findByText('Call an agent by voice')
    expect(screen.getByText('Stop a run')).toBeInTheDocument()
    expect(screen.queryByText('Chat asks before risky commands')).not.toBeInTheDocument()
    expect(screen.getByText(/This edition covers/)).toBeInTheDocument()
  })

  it('offers the next step when the period holds nothing', async () => {
    mount('/features/whats-new?from=2020-01-01&to=2020-01-31')
    await screen.findByText(/Nothing changed in this period/)
    expect(screen.getByRole('link', { name: 'Show every period' })).toHaveAttribute(
      'href',
      '/features/whats-new?range=all',
    )
  })
})
