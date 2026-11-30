import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import { toastShown } from '../../test-toasts'

const PILOT = '/admin/semantic-sources'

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

const GIT_SOURCE = {
  id: 's1',
  name: 'Finance models',
  kind: 'git',
  adapter: 'native',
  config: { repo_url: 'https://example.com/semantics.git', glob: 'semantic/**/*.yaml' },
  enabled: true,
  scan_scope: 'semantic/**/*.yaml',
  last_sync_at: '2026-09-29T12:00:00Z',
  last_sync_status: 'ok',
  last_sync_error: null,
  owned_model_count: 3,
  owned_model_source_ref: 's1',
  created_at: null,
  updated_at: null,
}
const CONNECTION_SOURCE = {
  ...GIT_SOURCE,
  id: 's2',
  name: 'Snowflake native',
  kind: 'connection',
  adapter: 'snowflake_semantic',
  config: {},
  enabled: false,
  scan_scope: null,
  last_sync_at: null,
  last_sync_status: null,
  owned_model_count: 0,
  owned_model_source_ref: null,
}
const SOURCES = [GIT_SOURCE, CONNECTION_SOURCE]

function rowOf(name: string) {
  return screen.getByText(name).closest('tr') as HTMLElement
}

function mount(overrides: Record<string, Handler> = {}, vaultToken = false) {
  handlers.set('GET /api/admin/semantic-sources', () => json(SOURCES))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    ...(vaultToken
      ? {
          switches: {
            plugins_destination: false,
            semantic_source_vault_token: true,
          },
        }
      : {}),
    route: PILOT,
    routes: [
      {
        path: PILOT,
        spa: true,
        section_tabs: [
          { label: 'Data packages', href: '/admin/data-packages', active: false },
          { label: 'Semantic sources', href: PILOT, active: true },
        ],
      },
    ],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PILOT] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('SemanticSourcesPage', () => {
  it('filters sources ignoring accents and explains a miss', async () => {
    mount()
    await screen.findByText('Finance models')
    const box = screen.getByLabelText('Filter sources')
    await userEvent.type(box, 'FÍNANCE')
    expect(screen.getByText('Finance models')).toBeInTheDocument()
    await userEvent.clear(box)
    await userEvent.type(box, 'zzz-no-such-source')
    expect(await screen.findByText('No semantic source matches this filter.')).toBeInTheDocument()
  })

  it('renders one row per source with kind, adapter, status and models', async () => {
    mount()
    await screen.findByText('Finance models')
    expect(screen.getByText('git')).toBeInTheDocument()
    expect(screen.getByText('connection')).toBeInTheDocument()
    expect(screen.getByText('snowflake_semantic')).toBeInTheDocument()
    expect(within(rowOf('Finance models')).queryByText('Enabled')).toBeNull()
    expect(within(rowOf('Finance models')).queryByText('Synced')).toBeNull()
    expect(within(rowOf('Snowflake native')).getByText('Disabled')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '3 models' })).toHaveAttribute(
      'href',
      '/semantic-layer?tab=models&source_ref=s1',
    )
  })

  it('shows the section tabs shared with data packages', async () => {
    mount()
    await screen.findByText('Finance models')
    expect(screen.getByRole('tab', { name: 'Data packages' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Semantic sources' })).toBeInTheDocument()
  })

  it('shows the empty state when there are no sources', async () => {
    mount({ 'GET /api/admin/semantic-sources': () => json([]) })
    await screen.findByText('No semantic sources registered')
  })

  it('shows never-synced and unknown-model states', async () => {
    mount()
    await screen.findByText('Never synced')
    expect(screen.getByText('0 models')).toBeInTheDocument()
  })

  it('opens the add-source panel and creates a git source', async () => {
    mount({
      'POST /api/admin/semantic-sources': () => json({ ...GIT_SOURCE, id: 's3' }),
    })
    await screen.findByText('Finance models')
    await userEvent.click(screen.getByRole('button', { name: '+ Add semantic source' }))
    const dialog = screen.getByRole('dialog', { name: 'Add semantic source' })
    await userEvent.type(within(dialog).getByLabelText('Name'), 'New source')
    await userEvent.type(
      within(dialog).getByLabelText('Repository URL'),
      'https://example.com/repo.git',
    )
    await userEvent.type(within(dialog).getByLabelText('Glob'), 'semantic/**/*.yaml')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add source' }))
    await toastShown('Semantic source added')
    const post = calls.find((c) => c.method === 'POST' && c.path === '/api/admin/semantic-sources')
    expect(post?.body).toEqual({
      name: 'New source',
      kind: 'git',
      adapter: 'native',
      config: { repo_url: 'https://example.com/repo.git', glob: 'semantic/**/*.yaml' },
      enabled: true,
      include_models: null,
      exclude_models: [],
      exclude_objects: {},
      sync_interval_hours: 6,
    })
  })

  it('stores the access token typed in the add-source panel after the source is created', async () => {
    mount(
      {
        'POST /api/admin/semantic-sources': () => json({ ...GIT_SOURCE, id: 's3' }),
        'PUT /api/admin/semantic-sources/s3/secret': () => new Response(null, { status: 204 }),
      },
      true,
    )
    await screen.findByText('Finance models')
    await userEvent.click(screen.getByRole('button', { name: '+ Add semantic source' }))
    const dialog = screen.getByRole('dialog', { name: 'Add semantic source' })
    await userEvent.type(within(dialog).getByLabelText('Name'), 'Private')
    await userEvent.type(
      within(dialog).getByLabelText('Repository URL'),
      'https://example.com/private.git',
    )
    await userEvent.type(within(dialog).getByLabelText('Glob'), 'semantic/**/*.yaml')
    await userEvent.type(within(dialog).getByLabelText(/Access token/), 'tok-123')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add source' }))
    await toastShown('Semantic source added')
    const put = calls.find((c) => c.method === 'PUT' && c.path.endsWith('/s3/secret'))
    expect(put?.body).toEqual({ value: 'tok-123' })
    const post = calls.find((c) => c.method === 'POST' && c.path === '/api/admin/semantic-sources')
    expect(JSON.stringify(post?.body)).not.toContain('tok-123')
  })

  it('asks before removing a stored token and removes it only on confirm', async () => {
    mount(
      {
        'GET /api/admin/semantic-sources': () =>
          json([{ ...GIT_SOURCE, secret_stored: true }, CONNECTION_SOURCE]),
        'DELETE /api/admin/semantic-sources/s1/secret': () => new Response(null, { status: 204 }),
      },
      true,
    )
    await screen.findByText('Finance models')
    await userEvent.click(
      within(rowOf('Finance models')).getByRole('button', { name: 'Replace token' }),
    )
    const panel = await screen.findByRole('dialog', { name: 'Replace access token' })
    await userEvent.click(within(panel).getByRole('button', { name: 'Remove token' }))
    const confirm = await screen.findByRole('dialog', { name: 'Remove the access token?' })
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(within(confirm).getByRole('button', { name: 'Cancel' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(within(panel).getByRole('button', { name: 'Remove token' }))
    const again = await screen.findByRole('dialog', { name: 'Remove the access token?' })
    await userEvent.click(within(again).getByRole('button', { name: 'Remove token' }))
    await toastShown('Access token removed')
    expect(
      calls.some(
        (c) => c.method === 'DELETE' && c.path === '/api/admin/semantic-sources/s1/secret',
      ),
    ).toBe(true)
  })

  it('offers Set token on a git row only while the switch is on', async () => {
    const { unmount } = mount({}, true)
    await screen.findByText('Finance models')
    expect(
      within(rowOf('Finance models')).getByRole('button', { name: 'Set token' }),
    ).toBeInTheDocument()
    expect(
      within(rowOf('Snowflake native')).queryByRole('button', { name: 'Set token' }),
    ).toBeNull()
    unmount()
    mount()
    await screen.findByText('Finance models')
    expect(within(rowOf('Finance models')).queryByRole('button', { name: 'Set token' })).toBeNull()
  })

  it('opens a blank add-source panel after a successful create', async () => {
    mount({
      'POST /api/admin/semantic-sources': () => json({ ...GIT_SOURCE, id: 's3' }),
    })
    await screen.findByText('Finance models')
    await userEvent.click(screen.getByRole('button', { name: '+ Add semantic source' }))
    const dialog = screen.getByRole('dialog', { name: 'Add semantic source' })
    await userEvent.type(within(dialog).getByLabelText('Name'), 'Finance')
    await userEvent.type(
      within(dialog).getByLabelText('Repository URL'),
      'https://example.com/a.git',
    )
    await userEvent.type(within(dialog).getByLabelText('Glob'), 'semantic/**/*.yaml')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add source' }))
    await toastShown('Semantic source added')
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: 'Add semantic source' })).not.toBeInTheDocument(),
    )
    const add = screen.getByRole('button', { name: '+ Add semantic source' })
    await waitFor(() => expect(add).toHaveFocus())
    await userEvent.click(add)
    const reopened = await screen.findByRole('dialog', { name: 'Add semantic source' })
    expect(within(reopened).getByLabelText('Name')).toHaveValue('')
    expect(within(reopened).getByLabelText('Repository URL')).toHaveValue('')
    expect(within(reopened).getByLabelText('Glob')).toHaveValue('')
  })

  it('returns focus to the add button when the panel is cancelled', async () => {
    mount()
    await screen.findByText('Finance models')
    const add = screen.getByRole('button', { name: '+ Add semantic source' })
    await userEvent.click(add)
    const dialog = screen.getByRole('dialog', { name: 'Add semantic source' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: 'Add semantic source' })).not.toBeInTheDocument(),
    )
    await waitFor(() => expect(add).toHaveFocus())
  })

  it('rejects a git source missing the repo URL without calling the server', async () => {
    mount()
    await screen.findByText('Finance models')
    await userEvent.click(screen.getByRole('button', { name: '+ Add semantic source' }))
    const dialog = screen.getByRole('dialog', { name: 'Add semantic source' })
    await userEvent.type(within(dialog).getByLabelText('Name'), 'New source')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add source' }))
    await toastShown('Repository URL is required for a git source')
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })

  it('syncs a source and reports the result', async () => {
    mount({
      'POST /api/admin/semantic-sources/s1/sync': () =>
        json({ models_written: 2, models_unchanged: 1, models_pruned: [], invalid: [] }),
    })
    await screen.findByText('Finance models')
    await userEvent.click(within(rowOf('Finance models')).getByRole('button', { name: 'Sync now' }))
    await toastShown('Synced — written 2, unchanged 1')
  })

  it('toggles a source', async () => {
    mount({
      'PUT /api/admin/semantic-sources/s1': () => json({ ...GIT_SOURCE, enabled: false }),
    })
    await screen.findByText('Finance models')
    await userEvent.click(within(rowOf('Finance models')).getByRole('button', { name: 'Disable' }))
    await toastShown('Source disabled')
    const put = calls.find((c) => c.method === 'PUT' && c.path === '/api/admin/semantic-sources/s1')
    expect(put?.body).toEqual({ enabled: false })
  })

  it('deletes after confirmation', async () => {
    mount({
      'DELETE /api/admin/semantic-sources/s1': () => new Response(null, { status: 204 }),
    })
    await screen.findByText('Finance models')
    await userEvent.click(within(rowOf('Finance models')).getByRole('button', { name: 'Delete' }))
    const dialog = screen.getByRole('dialog', { name: 'Delete semantic source?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await toastShown('Semantic source deleted')
    expect(
      calls.some((c) => c.method === 'DELETE' && c.path === '/api/admin/semantic-sources/s1'),
    ).toBe(true)
  })

  it('disables the confirm button while the delete request is in flight', async () => {
    let finishDelete: ((r: Response) => void) | undefined
    mount({
      'DELETE /api/admin/semantic-sources/s1': () =>
        new Promise<Response>((resolve) => {
          finishDelete = resolve
        }),
    })
    await screen.findByText('Finance models')
    await userEvent.click(within(rowOf('Finance models')).getByRole('button', { name: 'Delete' }))
    const dialog = screen.getByRole('dialog', { name: 'Delete semantic source?' })
    const confirm = within(dialog).getByRole('button', { name: 'Delete' })
    await userEvent.click(confirm)
    await waitFor(() => expect(confirm).toBeDisabled())

    finishDelete?.(new Response(null, { status: 204 }))
    await toastShown('Semantic source deleted')
  })

  it('shows the failure text and toast when the list request fails', async () => {
    mount({ 'GET /api/admin/semantic-sources': () => json({ detail: 'boom' }, 500) })
    await screen.findByText('Failed to load: boom')
    await toastShown(
      'Failed to load sources: Something went wrong on the server. Reload the page and try again.',
      'error',
    )
  })
})
