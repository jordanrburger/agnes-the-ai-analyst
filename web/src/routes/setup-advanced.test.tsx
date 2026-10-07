import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../api/client'
import type { Bootstrap } from '../bootstrap'
import { createAppRouter } from '../router'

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
  document.title = ''
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const GUIDE = {
  workspace_dir: 'acme-workspace',
  markdown: [
    '## VSCode',
    '',
    'Open `acme-workspace` in VS Code.',
    '',
    '## Plugins',
    '',
    '```',
    '/plugin install superpowers@claude-plugins-official',
    '```',
    '',
    '## Tips',
    '',
    '### Claude plan',
    '',
    'Pick the plan that fits.',
  ].join('\n'),
}

function mount(guide: Handler = () => json(GUIDE)) {
  handlers.set('GET /api/setup-advanced', guide)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const route = '/setup-advanced'
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Acme Data Analyst', brand_short: 'Acme' },
    route,
    routes: [{ path: '/setup-advanced', spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [route] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('/setup-advanced', () => {
  it('renders the header and the guide with the anchors other pages link to', async () => {
    mount()
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Go deeper into your AI workspace' }),
    ).toBeTruthy()
    expect(screen.getByText('Advanced setup')).toBeTruthy()
    expect(screen.getByRole('heading', { level: 2, name: 'VSCode' }).id).toBe('vscode')
    expect(screen.getByRole('heading', { level: 3, name: 'Claude plan' }).id).toBe('claude-plan')
    expect(screen.getByText('acme-workspace').tagName).toBe('CODE')
    expect(screen.getByText(/\/plugin install superpowers/)).toBeTruthy()
  })

  it('lists the sections in the table of contents', async () => {
    mount()
    const toc = await screen.findByRole('navigation', { name: 'On this page' })
    expect(within(toc).getByRole('link', { name: 'Plugins' }).getAttribute('href')).toBe('#plugins')
  })

  it('names the instance in the document title and links back to the setup guide', async () => {
    mount()
    expect(await screen.findByRole('link', { name: 'setup guide' })).toBeTruthy()
    expect(screen.getByRole('link', { name: 'setup guide' }).getAttribute('href')).toBe('/setup')
    expect(document.title).toBe('Advanced setup — Acme Analyst')
  })

  it('shows a failure for a server error', async () => {
    mount(() => json({ detail: 'boom' }, 500))
    expect(await screen.findByText('Failed to load the advanced setup guide.')).toBeTruthy()
  })
})
