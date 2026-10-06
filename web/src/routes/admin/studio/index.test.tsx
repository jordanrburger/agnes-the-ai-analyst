import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'
import { handoff } from '../../__root'

const PILOT = '/admin/studio'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const toasts: { msg: string; kind?: string }[] = []

beforeEach(() => {
  handlers.clear()
  toasts.length = 0
  window.localStorage.clear()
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
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const DOMAINS = [
  { slug: 'data-packages', title: 'Data packages', subtitle: 'Build a data package' },
  { slug: 'mcp', title: 'MCP sources', subtitle: 'Connect an MCP server' },
]

function mount(opts: { isAdmin?: boolean; domains?: typeof DOMAINS } = {}) {
  handlers.set('GET /api/studio/domains', () => json(opts.domains ?? DOMAINS))
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: opts.isAdmin ?? false },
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

describe('StudioIndexPage', () => {
  it('renders one card per domain, linking to its page', async () => {
    mount()
    await screen.findByText('Data packages')
    expect(screen.getByRole('link', { name: /Data packages/ })).toHaveAttribute(
      'href',
      '/admin/studio/data-packages',
    )
    expect(screen.getByRole('link', { name: /MCP sources/ })).toHaveAttribute(
      'href',
      '/admin/studio/mcp',
    )
  })

  it('shows the instance brand in the eyebrow, like the legacy page', async () => {
    mount()
    await screen.findByText('Data packages')
    expect(screen.getByText('Agnes Studio')).toBeInTheDocument()
  })

  it('shows the admin moderation-queue notice only for an admin', async () => {
    mount({ isAdmin: true })
    await screen.findByText('Data packages')
    expect(screen.getByRole('link', { name: 'moderation queue' })).toHaveAttribute(
      'href',
      '/admin/studio/suggestions',
    )
  })

  it('hides the moderation-queue notice for a non-admin', async () => {
    mount({ isAdmin: false })
    await screen.findByText('Data packages')
    expect(screen.queryByRole('link', { name: 'moderation queue' })).toBeNull()
  })

  it('shows the legacy empty-state text when there are no domains', async () => {
    mount({ domains: [] })
    await screen.findByText('No authoring domains available.')
  })

  it('shows cards only, with no table switch', async () => {
    mount()
    await screen.findByText('Data packages')
    expect(screen.queryByRole('radio', { name: 'Table view' })).toBeNull()
    expect(screen.queryByRole('table')).toBeNull()
    expect(screen.getByRole('link', { name: /Data packages/ })).toHaveAttribute(
      'href',
      '/admin/studio/data-packages',
    )
  })

  it('links the subtitle too, so a middle-click anywhere in the text opens a new tab', async () => {
    mount()
    await screen.findByText('Build a data package')
    expect(screen.getByText('Build a data package').closest('a')).toHaveAttribute(
      'href',
      '/admin/studio/data-packages',
    )
  })

  it('navigates when the card padding outside its link is clicked', async () => {
    const go = vi.spyOn(handoff, 'go').mockImplementation(() => {})
    mount()
    await screen.findByText('Data packages')
    const card = screen.getByText('Data packages').closest('article') as HTMLElement
    await userEvent.click(card)
    expect(go).toHaveBeenCalledWith('/admin/studio/data-packages')
  })
})
