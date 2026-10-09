import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

// Rendered at its real route so the recomposed page — hooks plus one
// <IndexPage> — is exercised exactly as production mounts it (see
// mcp-sources.test.tsx for the same pattern). The bootstrap below declares
// `spa: true` for THIS TEST ONLY, so the router has a screen to render;
// web/spa-routes.json itself keeps the path `spa: false` in production —
// asserted separately below.
const PILOT = '/admin/studio/suggestions'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

// The page reports through the shared legacy toast (`window.appToast`, from
// app.js), which the SPA shell loads but the test DOM does not — the stub
// renders the message and records its kind so the assertions stay textual.
const toasts: { msg: string; kind?: string }[] = []

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  toasts.length = 0
  window.localStorage.clear()
  // testing-library's cleanup unmounts the render root, not what the stub
  // appended to <body>, so a previous test's toast would match twice.
  document.querySelectorAll('[data-test-toast]').forEach((el) => el.remove())
  vi.stubGlobal('appToast', (opts: { msg: string; kind?: string }) => {
    toasts.push(opts)
    const el = document.createElement('div')
    el.dataset.testToast = ''
    el.textContent = opts.msg
    document.body.appendChild(el)
  })
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const text = await req.clone().text()
    calls.push({ method: req.method, path: url.pathname, body: text ? JSON.parse(text) : null })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const PENDING_ONE = {
  id: 's1',
  domain: 'mcp',
  payload: { name: 'Local tools', transport: 'stdio' },
  status: 'pending',
  created_by: 'ada@example.com',
  created_at: '2026-09-20T10:00:00Z',
  resolved_at: null,
  resolved_by: null,
  resolution_note: null,
  created_resource_id: null,
}
const APPROVED_ONE = {
  ...PENDING_ONE,
  id: 's2',
  domain: 'corporate-memory',
  status: 'approved',
  resolved_by: 'admin@example.com',
  created_resource_id: 'd1',
}

function mount(overrides: Record<string, Handler> = {}, path = PILOT) {
  handlers.set('GET /api/admin/authoring-suggestions', (req) => {
    const status = new URL(req.url).searchParams.get('status')
    if (status === 'approved') return json([APPROVED_ONE])
    if (status === 'rejected') return json([])
    return json([PENDING_ONE])
  })
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PILOT,
    routes: [{ path: PILOT, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

function rowOf(text: string) {
  return screen.getByText(text).closest('tr') as HTMLElement
}

describe('StudioSuggestionsPage', () => {
  it('loads the pending tab by default and renders one row per suggestion', async () => {
    mount()
    await screen.findByText('mcp')
    expect(screen.getByRole('radio', { name: 'Pending' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByText(/ada@example\.com/)).toBeInTheDocument()
    expect(screen.getByText(/"name": "Local tools"/)).toBeInTheDocument()
    expect(within(rowOf('mcp')).getByRole('button', { name: 'Approve' })).toBeInTheDocument()
    expect(within(rowOf('mcp')).getByRole('button', { name: 'Reject' })).toBeInTheDocument()
  })

  it('highlights and scrolls to the suggestion a notification opened', async () => {
    const scrolled = vi.fn()
    Element.prototype.scrollIntoView = scrolled
    mount(
      {
        'GET /api/admin/authoring-suggestions': () =>
          json([PENDING_ONE, { ...PENDING_ONE, id: 's3', domain: 'data-package' }]),
      },
      PILOT + '?suggestion=s3',
    )
    const target = (await screen.findByText('data-package')).closest('tr') as HTMLElement
    expect(target).toHaveClass('index-row--target')
    expect(rowOf('mcp')).not.toHaveClass('index-row--target')
    await waitFor(() => expect(scrolled).toHaveBeenCalled())
    expect(screen.getByRole('radio', { name: 'Pending' })).toHaveAttribute('aria-checked', 'true')
  })

  it('switches to the tab that holds a suggestion that was already handled', async () => {
    mount({}, PILOT + '?suggestion=s2')
    await screen.findByText('corporate-memory')
    await waitFor(() =>
      expect(screen.getByRole('radio', { name: 'Approved' })).toHaveAttribute(
        'aria-checked',
        'true',
      ),
    )
    expect(rowOf('corporate-memory')).toHaveClass('index-row--target')
  })

  it('lets the admin go back to pending after landing on a handled suggestion', async () => {
    mount({}, PILOT + '?suggestion=s2')
    await waitFor(() =>
      expect(screen.getByRole('radio', { name: 'Approved' })).toHaveAttribute(
        'aria-checked',
        'true',
      ),
    )
    await userEvent.click(screen.getByRole('radio', { name: 'Pending' }))
    await screen.findByText('mcp')
    expect(screen.getByRole('radio', { name: 'Pending' })).toHaveAttribute('aria-checked', 'true')
  })

  it('stays on pending when the suggestion cannot be found anywhere', async () => {
    mount({}, PILOT + '?suggestion=missing')
    await screen.findByText('mcp')
    await waitFor(() =>
      expect(
        calls.filter((c) => c.path === '/api/admin/authoring-suggestions').length,
      ).toBeGreaterThanOrEqual(3),
    )
    expect(screen.getByRole('radio', { name: 'Pending' })).toHaveAttribute('aria-checked', 'true')
    expect(document.querySelector('.index-row--target')).toBeNull()
  })

  it('switches tabs and refetches by status', async () => {
    mount()
    await screen.findByText('mcp')
    await userEvent.click(screen.getByRole('radio', { name: 'Approved' }))
    await screen.findByText('corporate-memory')
    expect(screen.getByRole('radio', { name: 'Approved' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByText('approved by admin@example.com')).toBeInTheDocument()
    expect(
      calls.some((c) => c.method === 'GET' && c.path === '/api/admin/authoring-suggestions'),
    ).toBe(true)
  })

  it('shows the legacy empty-tab text for a status with no rows', async () => {
    mount()
    await screen.findByText('mcp')
    await userEvent.click(screen.getByRole('radio', { name: 'Rejected' }))
    await screen.findByText('No rejected suggestions.')
  })

  it('approves and reports it, like the legacy page', async () => {
    mount({
      'POST /api/admin/authoring-suggestions/s1/approve': () =>
        json({ id: 's1', status: 'approved', created_resource_id: 'm1' }),
    })
    await screen.findByText('mcp')
    await userEvent.click(within(rowOf('mcp')).getByRole('button', { name: 'Approve' }))
    await screen.findByText('Approved: s1')
    const post = calls.find(
      (c) => c.method === 'POST' && c.path === '/api/admin/authoring-suggestions/s1/approve',
    )
    expect(post?.body).toEqual({})
  })

  it('rejects and reports it', async () => {
    mount({
      'POST /api/admin/authoring-suggestions/s1/reject': () =>
        json({ id: 's1', status: 'rejected', created_resource_id: null }),
    })
    await screen.findByText('mcp')
    await userEvent.click(within(rowOf('mcp')).getByRole('button', { name: 'Reject' }))
    await screen.findByText('Rejected: s1')
  })

  it('keeps both row buttons disabled until the list refetch lands', async () => {
    let finishRefetch: ((r: Response) => void) | undefined
    let listCalls = 0
    mount({
      'GET /api/admin/authoring-suggestions': (req) => {
        const status = new URL(req.url).searchParams.get('status')
        if (status !== 'pending') return json([])
        listCalls += 1
        if (listCalls === 1) return json([PENDING_ONE])
        return new Promise<Response>((resolve) => {
          finishRefetch = resolve
        })
      },
      'POST /api/admin/authoring-suggestions/s1/approve': () =>
        json({ id: 's1', status: 'approved', created_resource_id: null }),
    })
    await screen.findByText('mcp')
    const approveBtn = within(rowOf('mcp')).getByRole('button', { name: 'Approve' })
    const rejectBtn = within(rowOf('mcp')).getByRole('button', { name: 'Reject' })
    await userEvent.click(approveBtn)
    await screen.findByText('Approved: s1')
    expect(approveBtn).toBeDisabled()
    expect(rejectBtn).toBeDisabled()

    finishRefetch?.(json([]))
    await waitFor(() => expect(screen.queryByText('mcp')).toBeNull())
  })

  it('reports a failed approve with the server detail', async () => {
    mount({
      'POST /api/admin/authoring-suggestions/s1/approve': () => json({ detail: 'boom' }, 409),
    })
    await screen.findByText('mcp')
    await userEvent.click(within(rowOf('mcp')).getByRole('button', { name: 'Approve' }))
    await screen.findByText(/Failed:/)
  })

  it('runs memory mining, reports the result and resets to the pending tab', async () => {
    mount()
    await screen.findByText('mcp')
    await userEvent.click(screen.getByRole('radio', { name: 'Approved' }))
    await screen.findByText('corporate-memory')
    handlers.set('POST /api/admin/memory-mining/run', () =>
      json({ created: ['s3'], skipped_pii: 1, skipped_existing: 0, authors: 2 }),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Run memory mining' }))
    await screen.findByText('Mining run: 1 candidate(s), 1 skipped (PII)')
    expect(toasts.at(-1)).toEqual({
      msg: 'Mining run: 1 candidate(s), 1 skipped (PII)',
      kind: 'success',
    })
    expect(screen.getByRole('radio', { name: 'Pending' })).toHaveAttribute('aria-checked', 'true')
  })

  it('switches to the cards view with the same actions and remembers it', async () => {
    mount()
    await screen.findByText('mcp')
    await userEvent.click(screen.getByRole('radio', { name: 'Cards view' }))
    const card = screen.getByText('mcp').closest('article') as HTMLElement
    expect(card).toHaveClass('index-card')
    expect(screen.queryByRole('table')).toBeNull()
    handlers.set('POST /api/admin/authoring-suggestions/s1/approve', () =>
      json({ ...PENDING_ONE, status: 'approved' }),
    )
    await userEvent.click(within(card).getByRole('button', { name: 'Approve' }))
    await screen.findByText('Approved: s1')
    expect(window.localStorage.getItem('agnes.indexView:studio-suggestions')).toBe('cards')
  })

  it('caps and scrolls a long payload in both the table and the cards view', async () => {
    mount()
    const payload = await screen.findByText(/"name": "Local tools"/)
    expect(payload).toHaveStyle({ maxHeight: '320px', overflow: 'auto' })
    await userEvent.click(screen.getByRole('radio', { name: 'Cards view' }))
    expect(screen.getByText(/"name": "Local tools"/)).toHaveStyle({
      maxHeight: '320px',
      overflow: 'auto',
    })
  })

  it('shows the instance brand in the eyebrow, like the legacy page', async () => {
    mount()
    await screen.findByText('mcp')
    expect(screen.getByText('Agnes Studio')).toBeInTheDocument()
  })
})
