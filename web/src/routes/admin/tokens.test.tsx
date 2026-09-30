import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

// Rendered at its real route so the recomposed page — hooks plus one
// <IndexPage> — is exercised exactly as production mounts it (see
// mcp-sources.test.tsx for the same pattern). web/spa-routes.json keeps this
// path `spa: false` in production; the bootstrap below flips it to `true`
// FOR THIS TEST ONLY, so the router has a screen to render.
const PILOT = '/admin/tokens'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  window.localStorage.clear()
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

const NOW = Date.parse('2026-09-30T12:00:00Z')

const ACTIVE = {
  id: 't1',
  name: 'CI token',
  prefix: 'abcd1234',
  user_id: 'u1',
  user_email: 'ada@example.com',
  surface: 'all',
  created_at: new Date(NOW - 30 * 86_400_000).toISOString(),
  expires_at: new Date(NOW + 90 * 86_400_000).toISOString(),
  revoked_at: null,
  last_used_at: new Date(NOW - 3_600_000).toISOString(),
  last_used_ip: '10.0.0.1',
}
const EXPIRING = {
  ...ACTIVE,
  id: 't2',
  name: 'Almost-gone token',
  prefix: 'ef567890',
  user_email: 'bob@example.com',
  expires_at: new Date(NOW + 2 * 86_400_000).toISOString(),
  last_used_at: null,
  last_used_ip: null,
}
const EXPIRED = {
  ...ACTIVE,
  id: 't3',
  name: 'Dead token',
  prefix: 'ffff0000',
  user_email: 'carol@example.com',
  expires_at: new Date(NOW - 86_400_000).toISOString(),
}
const REVOKED = {
  ...ACTIVE,
  id: 't4',
  name: 'Pulled token',
  prefix: '99990000',
  user_email: 'dave@example.com',
  revoked_at: new Date(NOW - 5 * 86_400_000).toISOString(),
}
const ALL = [ACTIVE, EXPIRING, EXPIRED, REVOKED]

// The page opens on the cards view (matching the legacy page), so a
// "row" is an `<article>` by default; a test that switches to the table
// view finds a `<tr>` instead — either way it's the one wrapper around
// that token's whole record.
function rowOf(text: string) {
  const el = screen.getByText(text)
  return (el.closest('tr') ?? el.closest('article')) as HTMLElement
}

function mount(overrides: Record<string, Handler> = {}, entry: string = PILOT) {
  handlers.set('GET /auth/admin/tokens', () => json(ALL))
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
    routes: [
      {
        path: PILOT,
        spa: true,
        section_tabs: [
          { label: 'Users', href: '/admin/users', active: false },
          { label: 'Tokens', href: PILOT, active: true },
        ],
      },
    ],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('AdminTokensPage', () => {
  it('renders one row per token with owner, usage and status', async () => {
    mount()
    await screen.findByText('CI token')
    expect(screen.getByText('ada@example.com')).toBeInTheDocument()
    expect(within(rowOf('CI token')).getByText('active')).toHaveClass(
      'status-pill',
      'status-active',
    )
    expect(within(rowOf('Almost-gone token')).getByText('expiring')).toHaveClass(
      'status-pill',
      'status-expiring',
    )
    expect(within(rowOf('Dead token')).getByText('expired')).toHaveClass(
      'status-pill',
      'status-expired',
    )
    expect(within(rowOf('Pulled token')).getByText('revoked')).toHaveClass(
      'status-pill',
      'status-revoked',
    )
    expect(within(rowOf('CI token')).getByText(/from 10\.0\.0\.1/)).toBeInTheDocument()
    expect(within(rowOf('Almost-gone token')).getByText('Never used')).toBeInTheDocument()
  })

  it('shows the count strip over ALL tokens, unaffected by the status filter', async () => {
    mount()
    await screen.findByText('CI token')
    expect(screen.getByRole('button', { name: /Show all tokens/ })).toHaveTextContent('4')
    await userEvent.click(screen.getByRole('button', { name: /Show only active tokens/ }))
    expect(screen.getByRole('button', { name: /Show all tokens/ })).toHaveTextContent('4')
  })

  it('filters to a status on click and clears it on a second click', async () => {
    mount()
    await screen.findByText('CI token')
    const activeChip = screen.getByRole('button', { name: /Show only active tokens/ })
    await userEvent.click(activeChip)
    expect(activeChip).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByText('Pulled token')).toBeNull()
    expect(screen.getByText('CI token')).toBeInTheDocument()

    await userEvent.click(activeChip)
    expect(activeChip).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByText('Pulled token')).toBeInTheDocument()
  })

  it('never disables the currently active status chip', async () => {
    mount({ 'GET /auth/admin/tokens': () => json([REVOKED]) })
    await screen.findByText('Pulled token')
    const activeChip = screen.getByRole('button', { name: /Show only active tokens/ })
    expect(activeChip).toBeDisabled()
    const revokedChip = screen.getByRole('button', { name: /Show only revoked tokens/ })
    expect(revokedChip).toBeEnabled()
    await userEvent.click(revokedChip)
    expect(revokedChip).toBeEnabled()
  })

  it('searches by owner email', async () => {
    mount()
    await screen.findByText('CI token')
    await userEvent.type(screen.getByLabelText('Filter by owner email'), 'bob@')
    expect(screen.queryByText('CI token')).toBeNull()
    expect(screen.getByText('Almost-gone token')).toBeInTheDocument()
  })

  it('prefills the owner filter from the ?user= deep link, like the legacy page', async () => {
    mount({}, `${PILOT}?user=bob%40example.com`)
    await screen.findByText('Almost-gone token')
    expect(screen.getByLabelText('Filter by owner email')).toHaveValue('bob@example.com')
    expect(screen.queryByText('CI token')).toBeNull()
  })

  it('shows the no-match message when the filters exclude everything', async () => {
    mount()
    await screen.findByText('CI token')
    await userEvent.type(screen.getByLabelText('Filter by owner email'), 'zzz-nobody')
    expect(screen.getByText('No tokens match these filters.')).toBeInTheDocument()
  })

  it('sorts oldest first when the sort select is changed', async () => {
    mount()
    await screen.findByText('CI token')
    // Row order is easiest to read off the table view; the page opens on
    // cards, so switch first.
    await userEvent.click(screen.getByRole('radio', { name: 'Table view' }))
    expect(screen.getAllByRole('row')).toHaveLength(5) // header + 4 tokens
    await userEvent.click(screen.getByRole('combobox', { name: 'Sort tokens' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Owner A–Z' }))
    const rows = screen.getAllByRole('row').slice(1)
    const owners = rows.map((r) => within(r).getByText(/@example\.com/).textContent)
    expect(owners).toEqual([
      'ada@example.com',
      'bob@example.com',
      'carol@example.com',
      'dave@example.com',
    ])
  })

  it('shows the People section tabs', async () => {
    mount()
    await screen.findByText('CI token')
    expect(screen.getByRole('tab', { name: 'Tokens' })).toHaveAttribute('aria-selected', 'true')
  })

  it('revokes after confirmation and reports it, like the legacy page', async () => {
    mount({ 'DELETE /auth/admin/tokens/t1': () => new Response(null, { status: 204 }) })
    await screen.findByText('CI token')
    await userEvent.click(
      within(rowOf('CI token')).getByRole('button', { name: /Revoke token CI token/ }),
    )
    expect(screen.getByText('CI token', { selector: 'strong' })).toBeInTheDocument()
    const dialog = screen.getByRole('dialog', { name: 'Revoke this token?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Revoke token' }))
    await screen.findByText('Token revoked')
    expect(calls.some((c) => c.method === 'DELETE' && c.path === '/auth/admin/tokens/t1')).toBe(
      true,
    )
  })

  it('disables the confirm button while the revoke request is in flight', async () => {
    let finishRevoke: ((r: Response) => void) | undefined
    mount({
      'DELETE /auth/admin/tokens/t1': () =>
        new Promise<Response>((resolve) => {
          finishRevoke = resolve
        }),
    })
    await screen.findByText('CI token')
    await userEvent.click(
      within(rowOf('CI token')).getByRole('button', { name: /Revoke token CI token/ }),
    )
    const dialog = screen.getByRole('dialog', { name: 'Revoke this token?' })
    const confirm = within(dialog).getByRole('button', { name: 'Revoke token' })
    await userEvent.click(confirm)
    await waitFor(() => expect(confirm).toBeDisabled())

    finishRevoke?.(new Response(null, { status: 204 }))
    await screen.findByText('Token revoked')
  })

  it('reports a failed revoke with the server detail', async () => {
    mount({ 'DELETE /auth/admin/tokens/t1': () => json({ detail: 'boom' }, 400) })
    await screen.findByText('CI token')
    await userEvent.click(
      within(rowOf('CI token')).getByRole('button', { name: /Revoke token CI token/ }),
    )
    const dialog = screen.getByRole('dialog', { name: 'Revoke this token?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Revoke token' }))
    await screen.findByText('Failed: boom')
  })

  it('disables the revoke button for an already-revoked token', async () => {
    mount()
    await screen.findByText('Pulled token')
    expect(
      within(rowOf('Pulled token')).getByRole('button', { name: /Revoke token Pulled token/ }),
    ).toBeDisabled()
  })

  it('opens on the cards view by default, like the legacy page', async () => {
    mount()
    await screen.findByText('CI token')
    expect(screen.getByRole('radio', { name: 'Cards view' })).toHaveAttribute(
      'aria-checked',
      'true',
    )
    expect(screen.queryByRole('table')).toBeNull()
    const card = screen.getByText('CI token').closest('article') as HTMLElement
    expect(card).toHaveClass('index-card')
  })

  it('switches to the table view with the same actions and remembers it', async () => {
    mount({ 'DELETE /auth/admin/tokens/t1': () => new Response(null, { status: 204 }) })
    await screen.findByText('CI token')
    await userEvent.click(screen.getByRole('radio', { name: 'Table view' }))
    expect(screen.getByRole('table')).toBeInTheDocument()
    await userEvent.click(
      within(rowOf('CI token')).getByRole('button', { name: /Revoke token CI token/ }),
    )
    const dialog = screen.getByRole('dialog', { name: 'Revoke this token?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Revoke token' }))
    await screen.findByText('Token revoked')
    expect(window.localStorage.getItem('agnes.indexView:admin-tokens')).toBe('table')
  })

  it('tints a revoked or expired record in both views, like the legacy page', async () => {
    mount()
    await screen.findByText('CI token')
    // Cards view (the default): whole-card class.
    expect(rowOf('Pulled token')).toHaveClass('index-card', 'is-revoked')
    expect(rowOf('Dead token')).toHaveClass('index-card', 'is-expired')
    expect(rowOf('CI token')).toHaveClass('index-card')
    expect(rowOf('CI token')).not.toHaveClass('is-revoked', 'is-expired')

    // Table view: same classes, on the `<tr>` instead.
    await userEvent.click(screen.getByRole('radio', { name: 'Table view' }))
    expect(rowOf('Pulled token')).toHaveClass('is-revoked')
    expect(rowOf('Dead token')).toHaveClass('is-expired')
    expect(rowOf('CI token')).not.toHaveClass('is-revoked', 'is-expired')
  })

  it('shows the legacy failure text and toast when the list request fails', async () => {
    mount({ 'GET /auth/admin/tokens': () => json({ detail: 'boom' }, 500) })
    await screen.findByText('Failed to load tokens: boom')
    expect(await screen.findByText('Failed to load tokens')).toHaveClass('toast', 'error')
  })
})
