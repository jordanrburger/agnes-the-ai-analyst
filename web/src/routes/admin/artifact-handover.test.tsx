import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PATH = '/admin/artifact-handover'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; search: string; body: unknown }[] = []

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
    calls.push({
      method: req.method,
      path: url.pathname,
      search: url.search,
      body: text ? JSON.parse(text) : null,
    })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const LEAVER = {
  id: 'u1',
  email: 'leaver@example.com',
  name: 'Lee Ver',
  deactivated_at: '2026-01-01T00:00:00Z',
}
const PROTECTED = {
  id: 'u3',
  email: 'root@example.com',
  name: 'Root',
  deactivated_at: '2026-01-02T00:00:00Z',
}
const SUCCESSOR = { id: 'u2', email: 'next@example.com', name: 'Nina Next', active: true }

const OWNED = {
  owner: { ...LEAVER, active: false },
  artifact_count: 2,
  can_reassign: true,
  data: [
    {
      id: 'a1',
      title: 'Revenue board',
      title_hidden: false,
      details_hidden: false,
      status: 'published',
      data_mode: 'shared',
      warnings: [{ code: 'live_data', message: 'This artifact has live data.' }],
    },
    {
      id: 'a2',
      title: null,
      title_hidden: true,
      details_hidden: false,
      status: 'published',
      data_mode: 'none',
      warnings: [],
    },
  ],
  warning_counts: { live_data: 1, workflow: 1 },
  has_more: false,
  next_cursor: null,
  hidden_count: 0,
}

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/admin/artifacts/deactivated-owners', () =>
    json({
      data: [
        { owner: LEAVER, artifact_count: 2, can_reassign: true },
        { owner: PROTECTED, artifact_count: 1, can_reassign: false },
      ],
      total_owners: 2,
      total_artifacts: 3,
      has_more: false,
      next_cursor: null,
    }),
  )
  handlers.set('GET /api/admin/artifacts/owned-by/u1', () => json(OWNED))
  handlers.set('GET /api/users', () => json([SUCCESSOR]))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PATH,
    routes: [{ path: PATH, spa: true, section_tabs: [] }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PATH] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('AdminArtifactHandoverPage', () => {
  it('lists deactivated owners and says why a protected account cannot be moved', async () => {
    mount()
    await screen.findByText('Lee Ver')
    expect(screen.getByText('Super admin only')).toBeInTheDocument()
  })

  it('warns about every artifact the person owns before it reassigns all of them', async () => {
    mount({
      'POST /api/admin/artifacts/reassign': () =>
        json({
          results: [
            {
              artifact_id: 'a1',
              title: 'Revenue board',
              title_hidden: false,
              outcome: 'moved',
              warnings: [],
            },
            {
              artifact_id: 'a2',
              title: null,
              title_hidden: true,
              outcome: 'failed',
              error: { message: 'audience too wide' },
              warnings: [],
            },
          ],
          moved: 1,
          already_owned: 0,
          skipped: 0,
          failed: 1,
          remaining_owned: 1,
          next_after: null,
        }),
    })
    const user = userEvent.setup()
    await user.click(await screen.findByText('Lee Ver'))
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByText('Revenue board')
    expect(within(dialog).getByText('Private artifact')).toBeInTheDocument()
    await user.type(within(dialog).getByRole('combobox', { name: 'New owner' }), 'nina')
    await user.click(await screen.findByRole('option', { name: /Nina Next/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Hand over all (2)' }))
    expect(
      await within(dialog).findByText(/will be paused and lose its triggers/),
    ).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Hand over 2 artifacts' }))
    expect(await within(dialog).findByText(/audience too wide/)).toBeInTheDocument()
    expect(within(dialog).getByText(/1 artifact is still owned/)).toBeInTheDocument()
    const post = calls.find((c) => c.method === 'POST')
    expect(post?.body).toEqual({ from_user_id: 'u1', new_owner_user_id: 'u2' })
  })

  it('opens a deactivated person from Find a person, and does not let one be the new owner', async () => {
    mount({
      'GET /api/users': () =>
        json([
          SUCCESSOR,
          { id: 'u1', email: 'leaver@example.com', name: 'Lee Ver', active: false },
          { id: 'u4', email: 'gone@example.com', name: 'Dee Parted', active: false },
        ]),
    })
    const user = userEvent.setup()
    await screen.findByText('Super admin only')
    await user.type(screen.getByRole('combobox', { name: 'Find a person' }), 'lee')
    const option = await screen.findByRole('option', { name: /Lee Ver/ })
    expect(option).not.toHaveAttribute('aria-disabled', 'true')
    await user.click(option)
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByText('Revenue board')
    await user.type(within(dialog).getByRole('combobox', { name: 'New owner' }), 'lee')
    expect(await screen.findByRole('option', { name: /Deactivated/ })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })

  it('keeps draining while the server hands back a cursor', async () => {
    let round = 0
    mount({
      'POST /api/admin/artifacts/reassign': () => {
        round += 1
        return json({
          results: [
            {
              artifact_id: `a${round}`,
              title: `T${round}`,
              title_hidden: false,
              outcome: 'moved',
              warnings: [],
            },
          ],
          moved: 1,
          already_owned: 0,
          skipped: 0,
          failed: 0,
          remaining_owned: round === 1 ? 1 : 0,
          next_after: round === 1 ? 'a1' : null,
        })
      },
    })
    const user = userEvent.setup()
    await user.click(await screen.findByText('Lee Ver'))
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByText('Revenue board')
    await user.type(within(dialog).getByRole('combobox', { name: 'New owner' }), 'nina')
    await user.click(await screen.findByRole('option', { name: /Nina Next/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Hand over all (2)' }))
    await user.click(within(dialog).getByRole('button', { name: 'Hand over 2 artifacts' }))
    await waitFor(() => expect(calls.filter((c) => c.method === 'POST')).toHaveLength(2))
    expect(calls.filter((c) => c.method === 'POST')[1]?.body).toMatchObject({ after: 'a1' })
  })
})
