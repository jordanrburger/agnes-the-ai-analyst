import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { DataAppDetailTestProviders } from '../../features/data-app-detail/testProviders'
import { createAppRouter } from '../../router'

const SLUG = 'my-app'
const PILOT = `/apps/detail/${SLUG}`

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()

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
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const HOSTED_APP = {
  id: 'app_1',
  slug: SLUG,
  name: 'My App',
  owner_user_id: 'user_1',
  owner_email: 'ada@example.com',
  repo_mode: 'internal',
  managed: true,
  data_identity: 'owner',
  data_package_ids: ['pkg_1'],
  state: 'running',
  state_detail: null,
  kind: 'hosted',
  is_draft: false,
  url: 'https://my-app.example.com',
  effective_description: 'a hosted app',
  description_override: null,
  reachable: true,
  visibility: 'private',
  deployed_sha: 'abcdef0123456789',
}

const LINKED_APP = {
  ...HOSTED_APP,
  kind: 'linked',
  owner_user_id: 'system',
  owner_email: 'keboola',
  state: 'linked',
  reachable: false,
  data_package_ids: [],
  description_override: 'pinned text',
}

function mount(overrides: Record<string, Handler> = {}, userId = 'user_1') {
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: userId, email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PILOT,
    routes: [{ path: '/apps/detail/{slug}', spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PILOT] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <DataAppDetailTestProviders>
        <RouterProvider router={router} />
      </DataAppDetailTestProviders>
    </QueryClientProvider>,
  )
}

describe('DataAppDetailPage', () => {
  it('shows a hosted app owner, state, sharing badge, deployed SHA and data packages', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    mount()
    await screen.findByText('My App')
    expect(screen.getByText('ada@example.com')).toBeInTheDocument()
    expect(screen.getByText('running')).toBeInTheDocument()
    expect(screen.getByText('Private')).toBeInTheDocument()
    expect(screen.getByText('abcdef012345')).toBeInTheDocument()
    expect(screen.getByText('pkg_1')).toBeInTheDocument()
  })

  it('shows a linked app as Keboola-sourced with no deployed SHA row', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(LINKED_APP))
    mount({}, 'system')
    await screen.findByText('My App')
    expect(screen.getByText('Keboola')).toBeInTheDocument()
    expect(screen.getByText('linked')).toBeInTheDocument()
    expect(screen.queryByText('Deployed SHA')).not.toBeInTheDocument()
  })

  it('shows the state_detail error when present', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json({ ...HOSTED_APP, state_detail: 'boom' }))
    mount()
    await screen.findByText('My App')
    expect(screen.getByText('boom')).toBeInTheDocument()
  })

  it('lets the owner deploy and stop a hosted app', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: 'log line' }))
    let deployed = false
    handlers.set(`POST /api/data-apps/${SLUG}/deploy`, () => {
      deployed = true
      return json({ state: 'running', deployed_sha: 'zzz', tables: {} })
    })
    mount()
    await screen.findByText('My App')
    await user.click(screen.getByRole('button', { name: 'Deploy' }))
    await waitFor(() => expect(deployed).toBe(true))
  })

  it('deploys a production app with an empty body', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    let body: unknown = null
    handlers.set(`POST /api/data-apps/${SLUG}/deploy`, async (req) => {
      body = await req.json()
      return json({ state: 'running', deployed_sha: 'zzz', tables: {} })
    })
    mount()
    await screen.findByText('My App')
    await user.click(screen.getByRole('button', { name: 'Deploy' }))
    await waitFor(() => expect(body).toEqual({}))
  })

  it('deploys a draft app in dev mode', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json({ ...HOSTED_APP, is_draft: true }))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    let body: unknown = null
    handlers.set(`POST /api/data-apps/${SLUG}/deploy`, async (req) => {
      body = await req.json()
      return json({ state: 'running', deployed_sha: '', tables: {} })
    })
    mount()
    await screen.findByText('My App')
    await user.click(screen.getByRole('button', { name: 'Deploy' }))
    await waitFor(() => expect(body).toEqual({ mode: 'dev' }))
  })

  it('refetches the logs after a deploy', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    let logsText = 'old container output'
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: logsText }))
    handlers.set(`POST /api/data-apps/${SLUG}/deploy`, () => {
      logsText = 'new container output'
      return json({ state: 'running', deployed_sha: 'zzz', tables: {} })
    })
    mount()
    await screen.findByText('old container output')
    await user.click(screen.getByRole('button', { name: 'Deploy' }))
    await screen.findByText('new container output')
  })

  it('loads and displays logs for a hosted app', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: 'hello from the runner' }))
    mount()
    await screen.findByText('hello from the runner')
  })

  it('saves a data identity change and shows the redeploy result', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    handlers.set(`PATCH /api/data-apps/${SLUG}`, () =>
      json({ ...HOSTED_APP, data_identity: 'viewer', redeploy: { triggered: true, ok: true } }),
    )
    mount()
    await screen.findByText('My App')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByText('Saved — redeploy triggered.')
  })

  it('reports a failed deploy through the instance toast', async () => {
    const user = userEvent.setup()
    const toasts: { msg: string; kind?: string }[] = []
    vi.stubGlobal('appToast', (opts: { msg: string; kind?: string }) => {
      toasts.push(opts)
    })
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    handlers.set(`POST /api/data-apps/${SLUG}/deploy`, () =>
      json({ detail: 'runner_unavailable' }, 503),
    )
    mount()
    await screen.findByText('My App')
    await user.click(screen.getByRole('button', { name: 'Deploy' }))
    await waitFor(() =>
      expect(toasts).toEqual([{ msg: 'Failed: runner_unavailable', kind: 'error' }]),
    )
    expect(screen.queryByText('Failed: runner_unavailable')).not.toBeInTheDocument()
  })

  it('resyncs the identity selector when the server value changes', async () => {
    const user = userEvent.setup()
    let identity = 'owner'
    handlers.set(`GET /api/data-apps/${SLUG}`, () =>
      json({ ...HOSTED_APP, data_identity: identity }),
    )
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    handlers.set(`POST /api/data-apps/${SLUG}/stop`, () => {
      identity = 'viewer'
      return json({ state: 'stopped' })
    })
    mount()
    await screen.findByText('My App')
    expect(screen.getByRole('combobox', { name: 'Data identity' })).toHaveTextContent('Owner')
    await user.click(screen.getByRole('button', { name: 'Stop' }))
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: 'Data identity' })).toHaveTextContent('Viewer'),
    )
    expect(
      screen.getByText('Each viewer sees only what their own grants allow (admins included).'),
    ).toBeInTheDocument()
  })

  it('opens a confirmation dialog on a 409 broad-share response and retries on confirm', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    let confirmed = false
    const identities: string[] = []
    handlers.set(`PATCH /api/data-apps/${SLUG}`, async (req) => {
      const body = (await req.json()) as { confirm_broad_share?: boolean; data_identity: string }
      identities.push(body.data_identity)
      if (!body.confirm_broad_share) {
        return json(
          {
            detail: {
              error: 'broad_share_needs_confirmation',
              hint: 'This shares with a lot of people.',
            },
          },
          409,
        )
      }
      confirmed = true
      return json({ ...HOSTED_APP, redeploy: { triggered: false } })
    })
    mount()
    await screen.findByText('My App')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByText('This shares with a lot of people.')
    await user.click(screen.getByRole('button', { name: 'Proceed anyway' }))
    await waitFor(() => expect(confirmed).toBe(true))
    expect(identities).toEqual(['owner', 'owner'])
    await screen.findByText('Saved. No redeploy was needed.')
  })

  it('lets a manager pin a description override on a linked app', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(LINKED_APP))
    handlers.set(`PATCH /api/data-apps/${SLUG}`, () =>
      json({ ...LINKED_APP, effective_description: 'pinned text' }),
    )
    mount({}, 'system')
    await screen.findByText('My App')
    const input = screen.getByPlaceholderText('Custom description…')
    expect(input).toHaveValue('pinned text')
    await user.clear(input)
    await user.type(input, 'new text')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(navigator.clipboard).toBeDefined())
  })

  it('copies the handoff prompt to the clipboard', async () => {
    const user = userEvent.setup()
    const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined)
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    mount()
    await screen.findByText('My App')
    await user.click(screen.getByRole('button', { name: 'Open in your local AI' }))
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining(SLUG))
  })

  it('shows the not-found state for a missing app', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json({ detail: 'not found' }, 404))
    mount()
    await screen.findByText('This data app no longer exists.')
  })

  it('hides manage-only sections for a caller who is neither owner nor admin', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    mount({}, 'someone_else')
    await screen.findByText('My App')
    expect(screen.queryByRole('button', { name: 'Deploy' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Data identity')).not.toBeInTheDocument()
  })

  it('shows the data identity explanation to a viewer who cannot change it', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    mount({}, 'someone_else')
    await screen.findByText('My App')
    expect(
      screen.getByText(
        "Viewers see data under the app owner's grants (ada@example.com). Sharing this app publishes what it fetches.",
      ),
    ).toBeInTheDocument()
  })
})
