import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { KnowledgeDigestsPage } from './KnowledgeDigestsPage'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown; headers: Headers }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const text = await req.clone().text()
    calls.push({
      method: req.method,
      path: url.pathname,
      body: text ? JSON.parse(text) : null,
      headers: req.headers,
    })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const DIGESTS = [
  {
    id: 'd1',
    slug: 'arch',
    title: 'Architecture',
    status: 'fresh',
    status_reason: null,
    source_corpus_ids: ['c1'],
    generated_at: '2026-09-20T10:00:00Z',
    model: 'claude-sonnet-5',
  },
  {
    id: 'd2',
    slug: 'ops',
    title: 'Operations',
    status: 'stale',
    status_reason: 'source changed',
    source_corpus_ids: [],
    generated_at: null,
    model: null,
  },
  {
    id: 'd3',
    slug: 'sec',
    title: 'Security',
    status: 'pending',
    status_reason: null,
    source_corpus_ids: ['c1', 'c2'],
    generated_at: null,
    model: null,
  },
]

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/admin/knowledge-digests', () => json({ items: DIGESTS }))
  handlers.set('GET /api/collections', () =>
    json({
      items: [
        { id: 'c1', name: 'Docs' },
        { id: 'c2', name: 'Runbooks' },
      ],
    }),
  )
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  // Node's Request rejects relative URLs, hence the absolute base in tests only.
  const api = createApiClient('csrf-test', 'http://localhost')
  return render(
    <QueryClientProvider client={queryClient}>
      <KnowledgeDigestsPage api={api} />
    </QueryClientProvider>,
  )
}

describe('KnowledgeDigestsPage', () => {
  it('renders one row per digest with the legacy status pills', async () => {
    mount()
    await screen.findByText('Architecture')
    expect(screen.getByText('Fresh')).toHaveClass('status-pill', 'status-fresh')
    expect(screen.getByText('Stale')).toHaveAttribute('title', 'source changed')
    expect(screen.getByText('Pending')).toHaveClass('status-pending')
    expect(screen.queryByText('Loading digests…')).toBeNull()
    expect(screen.getAllByText('never')).toHaveLength(2)
  })

  it('shows the empty state when there are no digests', async () => {
    mount({ 'GET /api/admin/knowledge-digests': () => json({ items: [] }) })
    await screen.findByText('No maintained digests yet')
    expect(screen.queryByText('Loading digests…')).toBeNull()
  })

  it('fills the source-collections select from /api/collections', async () => {
    mount()
    await screen.findByText('Architecture')
    const select = screen.getByLabelText('Source collections')
    await waitFor(() => expect(within(select).getAllByRole('option')).toHaveLength(2))
    expect(within(select).getByRole('option', { name: 'Runbooks' })).toHaveValue('c2')
  })

  it('shows the no-match row when the filter excludes everything', async () => {
    mount()
    await screen.findByText('Architecture')
    await userEvent.type(screen.getByLabelText('Filter by slug or title'), 'zzz')
    expect(screen.getByText('No matches for "zzz"')).toHaveClass('kd-loading')
    expect(screen.queryByText('No maintained digests yet')).toBeNull()
  })

  it('refuses to save without a title, in the legacy validation order', async () => {
    mount()
    await screen.findByText('Architecture')
    await userEvent.click(screen.getByRole('button', { name: '+ New digest' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Title is required')).toHaveClass('toast', 'error')
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })

  it('creates a digest with the legacy POST body and the CSRF header', async () => {
    mount({
      'POST /api/admin/knowledge-digests': () =>
        json(
          {
            id: 'd4',
            slug: 'arch',
            title: 'Architecture',
            status: 'pending',
            status_reason: null,
            source_corpus_ids: [],
            generated_at: null,
            model: null,
          },
          201,
        ),
    })
    await screen.findByText('Architecture')
    await userEvent.click(screen.getByRole('button', { name: '+ New digest' }))
    await userEvent.type(screen.getByLabelText('Title'), 'Architecture')
    await userEvent.type(screen.getByLabelText('Slug'), 'arch')
    await userEvent.type(screen.getByLabelText('Standing instructions'), 'Keep it current')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByText('Digest created')
    const post = calls.find((c) => c.method === 'POST')
    expect(post?.body).toEqual({
      slug: 'arch',
      title: 'Architecture',
      instructions: 'Keep it current',
      source_corpus_ids: [],
    })
    expect(post?.headers.get('X-CSRF-Token')).toBe('csrf-test')
  })

  it('deletes after confirmation and reports it', async () => {
    mount({ 'DELETE /api/admin/knowledge-digests/d2': () => new Response(null, { status: 204 }) })
    await screen.findByText('Operations')
    const row = screen.getByText('Operations').closest('tr')
    await userEvent.click(within(row as HTMLElement).getByRole('button', { name: 'Delete' }))
    expect(
      screen.getByText('Remove "Operations"? Any resource grants for it will also be removed.'),
    ).toBeInTheDocument()
    // Several buttons read "Delete" (one per row + the confirm button): target by id like the legacy JS does.
    await userEvent.click(document.getElementById('confirm-ok-btn') as HTMLElement)
    await screen.findByText('Digest deleted')
    expect(
      calls.some((c) => c.method === 'DELETE' && c.path === '/api/admin/knowledge-digests/d2'),
    ).toBe(true)
  })

  it('shows the legacy failure text when the list request fails', async () => {
    mount({ 'GET /api/admin/knowledge-digests': () => json({ detail: 'boom' }, 500) })
    await screen.findByText('Failed to load: boom')
  })
})
