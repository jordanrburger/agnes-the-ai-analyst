import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const requests: Request[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const OPENED = '2026-11-10T09:00:00Z'

const HISTORY = {
  items: [
    {
      artifact_id: 'a-open',
      last_opened_at: OPENED,
      accessible: true,
      title: 'Pricing review',
      owner_name: 'Grace Hopper',
      web_url: '/artifacts/a-open',
    },
    {
      artifact_id: 'a-gone',
      last_opened_at: OPENED,
      accessible: false,
      title_seen: 'Old board deck',
    },
  ],
  next_cursor: null,
  effective_retention_days: 90,
  source: 'server',
}

const SETTINGS = {
  effective_retention_days: 90,
  user_retention_days: null,
  server_retention_days: 90,
}

beforeEach(() => {
  window.localStorage.setItem('agnes.artifacts-filters.layout', 'list')
  handlers.clear()
  requests.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    requests.push(req.clone())
    const handler = handlers.get(`${req.method} ${new URL(req.url).pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${req.url}` }, 500)
    return handler(req)
  })
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

function mount(
  recentlyOpened: boolean,
  url = '/artifacts',
  overrides: Record<string, Handler> = {},
) {
  handlers.set('GET /api/artifacts', () =>
    json({ data: [], total: 0, limit: 200, offset: 0, view: 'all' }),
  )
  handlers.set('GET /api/artifacts/facets', () => json({ status: {}, total: 0 }))
  handlers.set('GET /api/data-apps', () => json([]))
  handlers.set('GET /api/me/recent-artifacts', () => json(HISTORY))
  handlers.set('GET /api/me/recent-artifacts/settings', () => json(SETTINGS))
  handlers.set('DELETE /api/me/recent-artifacts', () => new Response(null, { status: 204 }))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: 'u-me', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/artifacts',
    routes: [{ path: '/artifacts', spa: true }],
    artifacts: { public_links: true, default_visibility: 'instance', host: null },
    switches: {
      plugins_destination: false,
      agents_inbox_next: false,
      artifact_recently_opened: recentlyOpened,
    },
  }
  const history = createMemoryHistory({ initialEntries: [url] })
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={createAppRouter(bootstrap, api, history)} />
    </QueryClientProvider>,
  )
}

const views = () => screen.findByRole('navigation', { name: 'Views' })

const historyReads = () =>
  requests.filter(
    (r) => r.method === 'GET' && new URL(r.url).pathname === '/api/me/recent-artifacts',
  ).length

function entry(id: string, title: string) {
  return {
    artifact_id: id,
    last_opened_at: OPENED,
    accessible: true,
    title,
    web_url: `/artifacts/${id}`,
  }
}

function deferred() {
  let resolve = () => {}
  const promise = new Promise<void>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

const deletes = () =>
  requests.filter(
    (r) => r.method === 'DELETE' && new URL(r.url).pathname === '/api/me/recent-artifacts',
  ).length

async function openMenuItem(user: ReturnType<typeof userEvent.setup>, name: string | RegExp) {
  await user.click(screen.getByRole('button', { name: 'More actions for Artifacts' }))
  await user.click(await screen.findByRole('menuitem', { name }))
}

describe('Recently opened', () => {
  it('has no tab and loads no history while the switch is off', async () => {
    mount(false, '/artifacts?view=recent')
    const nav = await views()
    expect(within(nav).queryByRole('link', { name: /Recently opened/ })).not.toBeInTheDocument()
    await waitFor(() =>
      expect(within(nav).getByRole('link', { current: 'page' })).toHaveTextContent('All I can see'),
    )
    expect(historyReads()).toBe(0)
  })

  it('shows a row you can no longer open as a dead row that only offers removal, after asking', async () => {
    const user = userEvent.setup()
    mount(true, '/artifacts?view=recent')
    const open = await screen.findByText('Pricing review')
    expect(open.closest('a')).toHaveAttribute('href', '/artifacts/a-open')
    const gone = screen.getByText('Old board deck').closest('[role="listitem"]') as HTMLElement
    expect(within(gone).getByText('You no longer have access')).toBeInTheDocument()
    expect(within(gone).queryByRole('link')).not.toBeInTheDocument()
    expect(
      within(gone)
        .getAllByRole('button')
        .map((b) => b.getAttribute('aria-label')),
    ).toEqual(['Remove “Old board deck” from history'])
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('search')).not.toBeInTheDocument()
    await user.click(within(gone).getByRole('button'))
    const dialog = await screen.findByRole('dialog', {
      name: 'Remove “Old board deck” from your history?',
    })
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(requests.filter((r) => r.method === 'POST')).toHaveLength(0)
  })

  it('Clear history asks first, then deletes the history and reads it again', async () => {
    const user = userEvent.setup()
    mount(true)
    await user.click(within(await views()).getByRole('link', { name: /Recently opened/ }))
    await screen.findByText('Pricing review')
    const before = historyReads()
    await openMenuItem(user, /^Clear history/)
    const dialog = await screen.findByRole('dialog')
    expect(deletes()).toBe(0)
    await user.click(within(dialog).getByRole('button', { name: 'Clear history' }))
    await waitFor(() => expect(deletes()).toBe(1))
    await waitFor(() => expect(historyReads()).toBeGreaterThan(before))
  })

  it('a clear drops the loaded pages, so Load more never continues the old cursor', async () => {
    const user = userEvent.setup()
    let cleared = false
    mount(true, '/artifacts?view=recent', {
      'GET /api/me/recent-artifacts': (req) => {
        if (cleared) return json({ ...HISTORY, items: [], next_cursor: null })
        const cursor = new URL(req.url).searchParams.get('cursor')
        return cursor === 'c1'
          ? json({ ...HISTORY, items: [entry('a-3', 'Third page row')], next_cursor: null })
          : json({ ...HISTORY, next_cursor: 'c1' })
      },
      'DELETE /api/me/recent-artifacts': () => {
        cleared = true
        return new Response(null, { status: 204 })
      },
    })
    await screen.findByText('Pricing review')
    await user.click(screen.getByRole('button', { name: 'Load more' }))
    await screen.findByText('Third page row')
    await openMenuItem(user, /^Clear history/)
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Clear history' }),
    )
    await screen.findByText('Nothing opened yet')
    const afterClear = requests.slice(requests.findIndex((r) => r.method === 'DELETE'))
    const reads = afterClear.filter(
      (r) => r.method === 'GET' && new URL(r.url).pathname === '/api/me/recent-artifacts',
    )
    expect(reads.length).toBeGreaterThan(0)
    expect(reads.every((r) => !new URL(r.url).searchParams.has('cursor'))).toBe(true)
    expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument()
  })

  it('a second Clear history waits for the first one instead of sending another', async () => {
    const user = userEvent.setup()
    const gate = deferred()
    mount(true, '/artifacts?view=recent', {
      'DELETE /api/me/recent-artifacts': async () => {
        await gate.promise
        return new Response(null, { status: 204 })
      },
    })
    await screen.findByText('Pricing review')
    await openMenuItem(user, /^Clear history/)
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Clear history' }))
    await waitFor(() => expect(deletes()).toBe(1))
    expect(within(dialog).getByRole('button', { name: 'Clearing…' })).toBeDisabled()
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await user.click(screen.getByRole('button', { name: 'More actions for Artifacts' }))
    expect(await screen.findByRole('menuitem', { name: /^Clear history/ })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    gate.resolve()
    await waitFor(() => expect(deletes()).toBe(1))
  })

  it('removing two rows at once sends both and keeps each Remove busy until its own answer', async () => {
    const user = userEvent.setup()
    const gate = deferred()
    mount(true, '/artifacts?view=recent', {
      'POST /api/me/recent-artifacts/remove': async () => {
        await gate.promise
        return new Response(null, { status: 204 })
      },
    })
    await screen.findByText('Pricing review')
    const first = screen.getByRole('button', { name: 'Remove “Pricing review” from history' })
    const second = screen.getByRole('button', { name: 'Remove “Old board deck” from history' })
    await user.click(first)
    await waitFor(() => expect(first).toBeDisabled())
    expect(second).toBeEnabled()
    await user.click(second)
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(second).toBeDisabled())
    await user.click(first)
    const removed = async () =>
      Promise.all(
        requests
          .filter((r) => r.method === 'POST' && r.url.endsWith('/api/me/recent-artifacts/remove'))
          .map(async (r) => ((await r.clone().json()) as { artifact_id: string }).artifact_id),
      )
    await waitFor(async () => expect(await removed()).toEqual(['a-open', 'a-gone']))
    gate.resolve()
  })

  it('saves the server limit when your own longer choice is capped by it', async () => {
    const user = userEvent.setup()
    const puts: unknown[] = []
    mount(true, '/artifacts?view=recent', {
      'GET /api/me/recent-artifacts/settings': () =>
        json({ effective_retention_days: 7, user_retention_days: 90, server_retention_days: 7 }),
      'PUT /api/me/recent-artifacts/settings': async (req) => {
        puts.push(await req.json())
        return json({
          effective_retention_days: 7,
          user_retention_days: 7,
          server_retention_days: 7,
        })
      },
    })
    await screen.findByText('Pricing review')
    await openMenuItem(user, 'History settings…')
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(puts).toEqual([{ retention_days: 7 }]))
  })

  it('pins the server default as your own choice when you follow the server today', async () => {
    const user = userEvent.setup()
    const puts: unknown[] = []
    mount(true, '/artifacts?view=recent', {
      'PUT /api/me/recent-artifacts/settings': async (req) => {
        puts.push(await req.json())
        return json({ ...SETTINGS, user_retention_days: 90 })
      },
    })
    await screen.findByText('Pricing review')
    await openMenuItem(user, 'History settings…')
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).queryByRole('button', { name: 'Follow server default' })).toBeNull()
    await user.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(puts).toEqual([{ retention_days: 90 }]))
  })
})
