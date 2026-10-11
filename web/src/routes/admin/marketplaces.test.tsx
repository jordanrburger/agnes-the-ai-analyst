import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PILOT = '/admin/marketplaces'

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

const MP = {
  id: 'acme',
  name: 'Acme Marketplace',
  url: 'https://github.com/acme/marketplace.git',
  branch: null,
  ref: null,
  description: null,
  curator_name: 'Jane Doe',
  curator_email: 'jane@example.com',
  is_builtin: false,
  has_token: false,
  token_env: null,
  token_set_by: null,
  token_set_at: null,
  token_expires_at: null,
  token_expires_in_days: null,
  token_expiry_status: null,
  plugin_count: 2,
  last_synced_at: null,
  last_error: null,
  last_commit_sha: null,
  registered_at: null,
  registered_by: null,
}

const PLUGIN = {
  name: 'my-plugin',
  version: '1.0.0',
  author_name: 'Jane',
  category: null,
  description: 'Does a thing',
  homepage: null,
  source_type: null,
  source_spec: null,
  admin_disabled: false,
  deprecated: false,
  deprecation_note: null,
  replacement: null,
}

function rowOf(name: string) {
  return screen.getByText(name).closest('tr') as HTMLElement
}

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/marketplaces', () => json([MP]))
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
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PILOT] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('MarketplacesPage', () => {
  it('renders one row per marketplace', async () => {
    mount()
    await screen.findByText('Acme Marketplace')
    expect(screen.getByText('acme')).toBeInTheDocument()
    expect(screen.getByText('Jane Doe')).toBeInTheDocument()
  })

  it('shows the empty state when there are no marketplaces', async () => {
    mount({ 'GET /api/marketplaces': () => json([]) })
    await screen.findByText('No marketplaces registered')
  })

  it('labels the git URL by repository name and owner and links the full URL', async () => {
    mount()
    const repo = await screen.findByText('marketplace')
    expect(screen.getByText('github.com/acme')).toBeInTheDocument()
    expect(repo.closest('a')).toHaveAttribute('href', 'https://github.com/acme/marketplace.git')
  })

  it('filters client-side on slug, name and url', async () => {
    mount()
    await screen.findByText('Acme Marketplace')
    await userEvent.type(screen.getByLabelText('Filter by slug, name, or URL'), 'zzz')
    expect(screen.getByText('No matches for "zzz"')).toBeInTheDocument()
  })

  it('registers a new marketplace from the Add sheet', async () => {
    mount({
      'POST /api/marketplaces': () => json({ ...MP, id: 'new-one', name: 'New One' }),
    })
    await screen.findByText('Acme Marketplace')
    await userEvent.click(screen.getByRole('button', { name: '+ Add marketplace' }))
    await userEvent.type(screen.getByLabelText('Display name'), 'New One')
    await userEvent.click(screen.getByLabelText('Slug (directory name)'))
    await userEvent.type(screen.getByLabelText('Git URL (https://)'), 'https://github.com/x/y.git')
    await userEvent.type(screen.getByLabelText(/Curator full name/), 'Jane Doe')
    await userEvent.type(screen.getByLabelText(/Curator email/), 'jane@example.com')
    await userEvent.click(screen.getByRole('button', { name: 'Register' }))
    await screen.findByText('Marketplace registered')
    const post = calls.find((c) => c.method === 'POST' && c.path === '/api/marketplaces')
    expect(post?.body).toMatchObject({ name: 'New One', slug: 'new-one' })
  })

  it('rejects mutually exclusive branch and ref on create', async () => {
    mount()
    await screen.findByText('Acme Marketplace')
    await userEvent.click(screen.getByRole('button', { name: '+ Add marketplace' }))
    await userEvent.type(screen.getByLabelText('Display name'), 'X')
    await userEvent.type(screen.getByLabelText('Slug (directory name)'), 'x')
    await userEvent.type(screen.getByLabelText('Git URL (https://)'), 'https://github.com/x/y.git')
    await userEvent.type(screen.getByLabelText('Branch (optional)'), 'main')
    await userEvent.type(screen.getByLabelText(/Pin to tag or commit SHA/), 'v1')
    await userEvent.type(screen.getByLabelText(/Curator full name/), 'Jane Doe')
    await userEvent.type(screen.getByLabelText(/Curator email/), 'jane@example.com')
    await userEvent.click(screen.getByRole('button', { name: 'Register' }))
    await screen.findByText('Branch and ref are mutually exclusive — set only one')
    expect(calls.some((c) => c.method === 'POST' && c.path === '/api/marketplaces')).toBe(false)
  })

  it('marks each empty required field instead of posting', async () => {
    mount()
    await screen.findByText('Acme Marketplace')
    await userEvent.click(screen.getByRole('button', { name: '+ Add marketplace' }))
    await userEvent.click(screen.getByRole('button', { name: 'Register' }))
    await screen.findByText('Display name is required')
    expect(screen.getByText('Slug is required')).toBeInTheDocument()
    expect(screen.getByText('Git URL is required')).toBeInTheDocument()
    expect(screen.getByText('Curator full name is required')).toBeInTheDocument()
    expect(screen.getByText('Curator email is required')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST' && c.path === '/api/marketplaces')).toBe(false)
  })

  it('shows a failed registration inside the Add sheet and keeps it open', async () => {
    mount({
      'POST /api/marketplaces': () => json({ detail: 'Slug already registered' }, 409),
    })
    await screen.findByText('Acme Marketplace')
    await userEvent.click(screen.getByRole('button', { name: '+ Add marketplace' }))
    await userEvent.type(screen.getByLabelText('Display name'), 'Acme')
    await userEvent.click(screen.getByLabelText('Slug (directory name)'))
    await userEvent.type(screen.getByLabelText('Git URL (https://)'), 'https://github.com/x/y.git')
    await userEvent.type(screen.getByLabelText(/Curator full name/), 'Jane Doe')
    await userEvent.type(screen.getByLabelText(/Curator email/), 'jane@example.com')
    await userEvent.click(screen.getByRole('button', { name: 'Register' }))
    const sheet = screen.getByRole('dialog', { name: 'Add marketplace' })
    expect(await within(sheet).findByText('Slug already registered')).toBeInTheDocument()
    expect(within(sheet).getByRole('button', { name: 'Register' })).toBeEnabled()
  })

  it('syncs a marketplace and shows the result panel', async () => {
    mount({
      'POST /api/marketplaces/acme/sync': () =>
        json({
          id: 'acme',
          name: 'Acme Marketplace',
          action: 'update',
          commit: 'abc1234',
          path: '/data/x',
          plugin_count: 3,
        }),
    })
    await screen.findByText('Acme Marketplace')
    await userEvent.click(
      within(rowOf('Acme Marketplace')).getByRole('button', { name: 'Sync now' }),
    )
    await screen.findByText('Sync OK')
    expect(screen.getByRole('dialog', { name: 'Sync result' })).toBeInTheDocument()
    expect(screen.getByText(/action: update/)).toBeInTheDocument()
  })

  it('flags a sync that finds zero plugins as an error', async () => {
    mount({
      'POST /api/marketplaces/acme/sync': () =>
        json({
          id: 'acme',
          name: 'Acme Marketplace',
          action: 'clone',
          commit: 'abc1234',
          path: '/data/x',
          plugin_count: 0,
        }),
    })
    await screen.findByText('Acme Marketplace')
    await userEvent.click(
      within(rowOf('Acme Marketplace')).getByRole('button', { name: 'Sync now' }),
    )
    await screen.findByText('Cloned, but no plugins found')
  })

  it('deletes with the purge checkbox checked by default', async () => {
    mount({ 'DELETE /api/marketplaces/acme': () => new Response(null, { status: 204 }) })
    await screen.findByText('Acme Marketplace')
    await userEvent.click(within(rowOf('Acme Marketplace')).getByRole('button', { name: 'Delete' }))
    const dialog = screen.getByRole('dialog', { name: 'Delete marketplace?' })
    expect(within(dialog).getByRole('checkbox')).toBeChecked()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await screen.findByText('Marketplace deleted')
    const del = calls.find((c) => c.method === 'DELETE' && c.path === '/api/marketplaces/acme')
    expect(del).toBeTruthy()
  })

  it('opens details and toggles a plugin off with the disable confirmation', async () => {
    mount({
      'GET /api/marketplaces/acme/plugins': () => json([PLUGIN]),
      'POST /api/marketplaces/acme/plugins/my-plugin/disable': () =>
        json({
          admin_disabled: true,
          marketplace_id: 'acme',
          plugin_name: 'my-plugin',
          revoked_grants: 0,
        }),
    })
    await screen.findByText('Acme Marketplace')
    await userEvent.click(
      within(rowOf('Acme Marketplace')).getByRole('button', { name: 'Details' }),
    )
    await screen.findByText('my-plugin')
    await userEvent.click(screen.getByRole('radio', { name: 'Off' }))
    const dialog = await screen.findByRole('dialog', { name: 'Disable plugin?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Disable plugin' }))
    await screen.findByText('Disabled my-plugin')
    const post = calls.find(
      (c) => c.method === 'POST' && c.path === '/api/marketplaces/acme/plugins/my-plugin/disable',
    )
    expect(post).toBeTruthy()
  })
  it('sends an empty branch when the admin clears it, so the PATCH removes it', async () => {
    mount({
      'GET /api/marketplaces': () => json([{ ...MP, branch: 'main' }]),
      'PATCH /api/marketplaces/acme': () => json(MP),
    })
    await screen.findByText('Acme Marketplace')
    await userEvent.click(within(rowOf('Acme Marketplace')).getByRole('button', { name: 'Edit' }))
    const branch = screen.getByLabelText('Branch')
    expect(branch).toHaveValue('main')
    await userEvent.clear(branch)
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    await screen.findByText('Marketplace updated')
    const patch = calls.find((c) => c.method === 'PATCH' && c.path === '/api/marketplaces/acme')
    expect(patch?.body).toMatchObject({ branch: '', ref: '' })
  })

  it('flags a token that expires within the week and sends the recorded expiry on edit', async () => {
    mount({
      'GET /api/marketplaces': () =>
        json([
          {
            ...MP,
            has_token: true,
            token_env: 'AGNES_MARKETPLACE_ACME_TOKEN',
            token_set_by: 'ops@example.com',
            token_set_at: '2026-10-01T10:00:00+00:00',
            token_expires_at: '2026-10-14T00:00:00+00:00',
            token_expires_in_days: 3,
            token_expiry_status: 'expiring',
          },
        ]),
      'PATCH /api/marketplaces/acme': () => json(MP),
    })
    await screen.findByText('Acme Marketplace')
    expect(screen.getByText('token expires in 3 days')).toBeInTheDocument()
    await userEvent.click(within(rowOf('Acme Marketplace')).getByRole('button', { name: 'Edit' }))
    const expiry = screen.getByLabelText('Token expires on')
    expect(expiry).toHaveValue('2026-10-14')
    await userEvent.clear(expiry)
    await userEvent.type(expiry, '2027-10-01')
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    await screen.findByText('Marketplace updated')
    const patch = calls.find((c) => c.method === 'PATCH' && c.path === '/api/marketplaces/acme')
    expect(patch?.body).toMatchObject({ token_expires_at: '2027-10-01' })
  })

  it('shows the next scheduled run under the Edit schedule field', async () => {
    mount()
    await screen.findByText('Acme Marketplace')
    await userEvent.click(within(rowOf('Acme Marketplace')).getByRole('button', { name: 'Edit' }))
    expect(screen.getByLabelText('Sync schedule')).toHaveValue('Daily at 03:00 UTC')
    expect(screen.getByText(/^Next run .+ Never synced yet\./)).toBeInTheDocument()
  })

  it('shows the plugin source and a safe homepage link in details', async () => {
    mount({
      'GET /api/marketplaces/acme/plugins': () =>
        json([
          { ...PLUGIN, source_type: 'github', homepage: 'https://example.com/docs' },
          { ...PLUGIN, name: 'sneaky', homepage: 'javascript:alert(1)' },
        ]),
    })
    await screen.findByText('Acme Marketplace')
    await userEvent.click(
      within(rowOf('Acme Marketplace')).getByRole('button', { name: 'Details' }),
    )
    await screen.findByText('my-plugin')
    expect(screen.getByText('github')).toBeInTheDocument()
    const links = screen.getAllByRole('link', { name: /homepage/ })
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveAttribute('href', 'https://example.com/docs')
    expect(links[0]).toHaveAttribute('target', '_blank')
    expect(links[0]).toHaveAttribute('rel', 'noopener noreferrer')
  })

  it('drops a pending plugin toggle when the details sheet closes', async () => {
    const BETA = { ...MP, id: 'beta', name: 'Beta Marketplace' }
    mount({
      'GET /api/marketplaces': () => json([MP, BETA]),
      'GET /api/marketplaces/acme/plugins': () => json([PLUGIN]),
      'GET /api/marketplaces/beta/plugins': () => json([PLUGIN]),
    })
    await screen.findByText('Acme Marketplace')
    await userEvent.click(
      within(rowOf('Acme Marketplace')).getByRole('button', { name: 'Details' }),
    )
    await screen.findByText('my-plugin')
    await userEvent.click(screen.getByRole('radio', { name: 'Off' }))
    expect(screen.getByRole('dialog', { name: 'Disable plugin?' })).toHaveClass('is-open')
    await userEvent.click(screen.getByRole('button', { name: 'Close' }))
    await userEvent.click(
      within(rowOf('Beta Marketplace')).getByRole('button', { name: 'Details' }),
    )
    await screen.findByText('my-plugin')
    expect(screen.getByRole('dialog', { name: 'Disable plugin?' })).not.toHaveClass('is-open')
    expect(calls.some((c) => c.method === 'POST' && c.path.includes('/plugins/'))).toBe(false)
  })

  it('warns about plugins granted to no group and drops the warning once granted', async () => {
    mount({
      'GET /api/marketplaces/acme/plugins': () => json([PLUGIN]),
      'GET /api/admin/grants': () => json([]),
    })
    const note = await screen.findByText('1 plugin granted to no group')
    expect(note.closest('#mp-ungranted-note')).not.toBeNull()
    expect(screen.getByRole('link', { name: 'Grant it to a group' })).toHaveAttribute(
      'href',
      '/admin/access?kind=marketplace_plugin',
    )
    expect(calls.some((c) => c.path === '/api/admin/grants')).toBe(true)
  })

  it('shows no warning when every plugin is granted', async () => {
    mount({
      'GET /api/marketplaces/acme/plugins': () => json([PLUGIN]),
      'GET /api/admin/grants': () =>
        json([
          {
            id: 'g1',
            group_id: 'grp',
            group_name: 'Everyone',
            resource_type: 'marketplace_plugin',
            resource_id: 'acme/my-plugin',
            requirement: 'available',
          },
        ]),
    })
    await screen.findByText('Acme Marketplace')
    await vi.waitFor(() => expect(calls.some((c) => c.path === '/api/admin/grants')).toBe(true))
    expect(screen.queryByText(/granted to no group/)).toBeNull()
  })

  it('does not count admin-disabled plugins as ungranted', async () => {
    mount({
      'GET /api/marketplaces/acme/plugins': () => json([{ ...PLUGIN, admin_disabled: true }]),
      'GET /api/admin/grants': () => json([]),
    })
    await screen.findByText('Acme Marketplace')
    await vi.waitFor(() => expect(calls.some((c) => c.path === '/api/admin/grants')).toBe(true))
    expect(screen.queryByText(/granted to no group/)).toBeNull()
  })

  it('refetches plugin grants after a disable that revokes them, so a re-enabled plugin is flagged', async () => {
    let grantsRevoked = false
    mount({
      'GET /api/marketplaces/acme/plugins': () => json([PLUGIN]),
      'GET /api/admin/grants': () =>
        json(
          grantsRevoked
            ? []
            : [
                {
                  id: 'g1',
                  group_id: 'grp',
                  group_name: 'Everyone',
                  resource_type: 'marketplace_plugin',
                  resource_id: 'acme/my-plugin',
                  requirement: 'available',
                },
              ],
        ),
      'POST /api/marketplaces/acme/plugins/my-plugin/disable': () => {
        grantsRevoked = true
        return json({
          admin_disabled: true,
          marketplace_id: 'acme',
          plugin_name: 'my-plugin',
          revoked_grants: 1,
        })
      },
      'POST /api/marketplaces/acme/plugins/my-plugin/enable': () =>
        json({ admin_disabled: false, marketplace_id: 'acme', plugin_name: 'my-plugin' }),
    })
    await screen.findByText('Acme Marketplace')
    await vi.waitFor(() => expect(calls.some((c) => c.path === '/api/admin/grants')).toBe(true))
    expect(screen.queryByText(/granted to no group/)).toBeNull()
    const grantReads = () => calls.filter((c) => c.path === '/api/admin/grants').length
    const before = grantReads()
    await userEvent.click(
      within(rowOf('Acme Marketplace')).getByRole('button', { name: 'Details' }),
    )
    await screen.findByText('my-plugin')
    await userEvent.click(screen.getByRole('radio', { name: 'Off' }))
    const dialog = await screen.findByRole('dialog', { name: 'Disable plugin?' })
    await userEvent.click(within(dialog).getByRole('checkbox'))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Disable plugin' }))
    await screen.findByText('Disabled my-plugin — revoked 1 grant')
    await vi.waitFor(() => expect(grantReads()).toBeGreaterThan(before))
  })
})
