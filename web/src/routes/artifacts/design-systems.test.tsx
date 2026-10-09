import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import type { DesignSystem } from '../../features/artifacts-design-systems/types'
import { AI_PROMPT } from '../../features/artifacts-design-systems/NewDesignSystemPanel'

const PILOT = '/artifacts/design-systems'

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

const ACME: DesignSystem = {
  id: 'ds1',
  slug: 'acme-brand',
  name: 'Acme brand',
  description: 'The Acme look',
  owner_user_id: 'u1',
  owner_email: 'owner@example.com',
  guide_url: 'https://reader.example.com/ds/acme-brand',
  forked_from: null,
  next_version: 2,
  head_version: 1,
}
const DRAFT: DesignSystem = {
  id: 'ds2',
  slug: 'draft-only',
  name: 'Draft only',
  description: null,
  owner_user_id: 'u1',
  owner_email: 'owner@example.com',
  guide_url: null,
  forked_from: null,
  next_version: 1,
  head_version: null,
}

function mount({
  isAdmin = true,
  rows = [ACME, DRAFT],
  readerHostConfigured = true,
  examples = [],
  overrides = {},
}: {
  isAdmin?: boolean
  rows?: DesignSystem[]
  readerHostConfigured?: boolean
  examples?: { slug: string; name: string; description?: string | null }[]
  overrides?: Record<string, Handler>
} = {}) {
  handlers.set('GET /api/design-systems', () =>
    json({ data: rows, reader_host_configured: readerHostConfigured }),
  )
  handlers.set('GET /api/admin/design-systems/examples', () => json({ data: examples }))
  handlers.set('GET /api/content-systems', () =>
    json({
      content_systems: [
        { ref: 'starter/report' },
        { ref: 'starter/memo' },
        { ref: 'starter/plain' },
      ],
    }),
  )
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'user@example.com', name: 'User', is_admin: isAdmin },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PILOT,
    routes: [{ path: PILOT, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PILOT] }))
  const view = render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return { ...view, queryClient }
}

describe('DesignSystemsRoute', () => {
  it('filters design systems and explains a miss', async () => {
    mount()
    await screen.findByText('Acme brand')
    await userEvent.type(screen.getByLabelText('Filter design systems'), 'zzz-no-such-system')
    expect(await screen.findByText('No design system matches this filter.')).toBeInTheDocument()
  })

  it('renders one card per design system with its badges and owner', async () => {
    mount()
    await screen.findByText('Acme brand')
    expect(screen.getByText('acme-brand')).toBeInTheDocument()
    expect(screen.getByText('v1')).toBeInTheDocument()
    expect(screen.getByText('no version yet')).toBeInTheDocument()
    expect(screen.getAllByText('owner@example.com').length).toBeGreaterThan(0)
    expect(screen.getByRole('link', { name: 'Style guide ↗' })).toHaveAttribute(
      'href',
      'https://reader.example.com/ds/acme-brand',
    )
  })

  it('shows the tab strip with a live count', async () => {
    mount()
    await screen.findByText('Acme brand')
    expect(screen.getByRole('tab', { name: 'Design systems (2)' })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    expect(screen.getByRole('tab', { name: 'Artifacts' })).toHaveAttribute('href', '/artifacts')
    expect(await screen.findByRole('tab', { name: 'Content systems (3)' })).toHaveAttribute(
      'href',
      '/artifacts/content-systems',
    )
  })

  it('counts content systems across every page of the list', async () => {
    mount({
      overrides: {
        'GET /api/content-systems': (req) => {
          const offset = Number(new URL(req.url).searchParams.get('offset') ?? 0)
          const size = offset === 0 ? 200 : 5
          return json({
            content_systems: Array.from({ length: size }, (_, i) => ({ ref: `s/${offset + i}` })),
          })
        },
      },
    })
    expect(await screen.findByRole('tab', { name: 'Content systems (205)' })).toBeInTheDocument()
  })

  it('keeps the Content systems tab when its count fails to load', async () => {
    mount({ overrides: { 'GET /api/content-systems': () => json({ detail: 'boom' }, 500) } })
    await screen.findByText('Acme brand')
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'GET' && c.path === '/api/content-systems')).toBe(true),
    )
    expect(screen.getByRole('tab', { name: 'Content systems' })).toBeInTheDocument()
  })

  it('offers the AI prompt in the New design system panel and copies it', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    mount()
    await screen.findByText('Acme brand')
    await userEvent.click(screen.getByRole('button', { name: 'New design system' }))
    expect(screen.getByText(/the Acme Analyst chat/)).toBeInTheDocument()
    expect(screen.getByLabelText('Prompt to give your agent')).toHaveValue(AI_PROMPT)
    await userEvent.click(screen.getByRole('button', { name: 'Copy prompt' }))
    expect(writeText).toHaveBeenCalledWith(AI_PROMPT)
    await screen.findByText('Prompt copied')
  })

  it('shows the empty state when there are no design systems', async () => {
    mount({ rows: [] })
    await screen.findByText('No design systems yet.')
  })

  it('does not query examples or show the starter callout for a non-admin', async () => {
    mount({ isAdmin: false, examples: [{ slug: 'exec-report', name: 'Executive report' }] })
    await screen.findByText('Acme brand')
    expect(calls.some((c) => c.path === '/api/admin/design-systems/examples')).toBe(false)
    expect(screen.queryByText('Starter design systems')).toBeNull()
  })

  it('shows the starter callout for an admin with missing examples and imports them', async () => {
    mount({
      examples: [
        { slug: 'exec-report', name: 'Executive report' },
        { slug: 'acme-brand', name: 'Acme brand' },
      ],
      overrides: {
        'POST /api/admin/design-systems/import-examples': () =>
          json({ imported: ['exec-report'], skipped: ['acme-brand'] }),
      },
    })
    await screen.findByText('Starter design systems')
    expect(screen.getByText(/Agnes ships 1 ready-made system/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Import the starter design systems' }))
    await screen.findByText('Imported 1 starter design system(s)')
  })

  it('keeps the import action when the examples list fails to load', async () => {
    mount({
      overrides: {
        'GET /api/admin/design-systems/examples': () => json({ detail: 'boom' }, 500),
        'POST /api/admin/design-systems/import-examples': () =>
          json({ imported: ['exec-report'], skipped: [] }),
      },
    })
    await screen.findByText(/could not check which starter systems/)
    await userEvent.click(screen.getByRole('button', { name: 'Import the starter design systems' }))
    await screen.findByText('Imported 1 starter design system(s)')
  })

  it('hides the import action when the starter bundles are not shipped', async () => {
    const { queryClient } = mount({
      overrides: {
        'GET /api/admin/design-systems/examples': () =>
          json({ detail: 'starter design systems are not available' }, 503),
      },
    })
    await screen.findByText('Acme brand')
    await waitFor(() =>
      expect(queryClient.getQueryState(['design-systems', 'examples'])?.status).toBe('error'),
    )
    expect(screen.queryByText(/could not check which starter systems/)).toBeNull()
    expect(screen.queryByRole('button', { name: 'Import the starter design systems' })).toBeNull()
  })

  it('trims the name before creating', async () => {
    mount({
      overrides: {
        'POST /api/design-systems': () =>
          json({ id: 'ds3', slug: 'new-one', name: 'New one', description: null }, 201),
      },
    })
    await screen.findByText('Acme brand')
    await userEvent.click(screen.getByRole('button', { name: 'New design system' }))
    await userEvent.type(screen.getByLabelText('Slug'), 'new-one')
    await userEvent.type(screen.getByLabelText('Name'), '  New one  ')
    await userEvent.click(screen.getByRole('button', { name: 'Create' }))
    await screen.findByText('Design system created')
    const post = calls.find((c) => c.method === 'POST' && c.path === '/api/design-systems')
    expect(post?.body).toEqual({ slug: 'new-one', name: 'New one', description: null })
  })

  it('does not close a reopened draft when an earlier create resolves', async () => {
    let resolveCreate: (r: Response) => void = () => {}
    mount({
      overrides: {
        'POST /api/design-systems': () =>
          new Promise<Response>((resolve) => {
            resolveCreate = resolve
          }),
      },
    })
    await screen.findByText('Acme brand')
    await userEvent.click(screen.getByRole('button', { name: 'New design system' }))
    await userEvent.type(screen.getByLabelText('Slug'), 'team-brand')
    await userEvent.type(screen.getByLabelText('Name'), 'Team brand')
    await userEvent.click(screen.getByRole('button', { name: 'Create' }))
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await userEvent.click(screen.getByRole('button', { name: 'New design system' }))
    await userEvent.type(await screen.findByLabelText('Slug'), 'new-brand')
    resolveCreate(json({ id: 'ds3', slug: 'team-brand', name: 'Team brand' }, 201))
    await screen.findByText('Design system created')
    expect(screen.getByLabelText('Slug')).toHaveValue('new-brand')
  })

  it('creates a design system from the New design system panel', async () => {
    mount({
      overrides: {
        'POST /api/design-systems': () =>
          json({ id: 'ds3', slug: 'new-one', name: 'New one', description: null }, 201),
      },
    })
    await screen.findByText('Acme brand')
    await userEvent.click(screen.getByRole('button', { name: 'New design system' }))
    await userEvent.type(screen.getByLabelText('Slug'), 'new-one')
    await userEvent.type(screen.getByLabelText('Name'), 'New one')
    await userEvent.click(screen.getByRole('button', { name: 'Create' }))
    await screen.findByText('Design system created')
    const post = calls.find((c) => c.method === 'POST' && c.path === '/api/design-systems')
    expect(post?.body).toEqual({ slug: 'new-one', name: 'New one', description: null })
  })

  it('shows the create error inline without closing the panel', async () => {
    mount({
      overrides: {
        'POST /api/design-systems': () => json({ detail: 'slug taken' }, 409),
      },
    })
    await screen.findByText('Acme brand')
    await userEvent.click(screen.getByRole('button', { name: 'New design system' }))
    await userEvent.type(screen.getByLabelText('Slug'), 'acme-brand')
    await userEvent.type(screen.getByLabelText('Name'), 'Acme brand')
    await userEvent.click(screen.getByRole('button', { name: 'Create' }))
    await screen.findByText('slug taken')
    expect(screen.getByLabelText('Slug')).toBeInTheDocument()
  })

  it('reopens the panel empty after a successful create', async () => {
    mount({
      overrides: {
        'POST /api/design-systems': () =>
          json({ id: 'ds3', slug: 'new-one', name: 'New one', description: null }, 201),
      },
    })
    await screen.findByText('Acme brand')
    await userEvent.click(screen.getByRole('button', { name: 'New design system' }))
    await userEvent.type(screen.getByLabelText('Slug'), 'new-one')
    await userEvent.type(screen.getByLabelText('Name'), 'New one')
    await userEvent.click(screen.getByRole('button', { name: 'Create' }))
    await screen.findByText('Design system created')
    await userEvent.click(screen.getByRole('button', { name: 'New design system' }))
    expect(await screen.findByLabelText('Slug')).toHaveValue('')
    expect(screen.getByLabelText('Name')).toHaveValue('')
  })

  it('reopens the panel empty after Cancel', async () => {
    mount()
    await screen.findByText('Acme brand')
    await userEvent.click(screen.getByRole('button', { name: 'New design system' }))
    await userEvent.type(screen.getByLabelText('Slug'), 'draft-one')
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await userEvent.click(screen.getByRole('button', { name: 'New design system' }))
    expect(await screen.findByLabelText('Slug')).toHaveValue('')
  })

  it('renders each gallery card inside a single frame', async () => {
    const { container } = mount()
    await screen.findByText('Acme brand')
    expect(container.querySelectorAll('.index-card').length).toBeGreaterThan(0)
    expect(container.querySelector('.index-card .dsg-card')).toBeNull()
  })
})
