import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PAGE = '/admin/mcp-sources/new'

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
  window.localStorage.clear()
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

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/admin/groups', () =>
    json([
      { id: 'g-admin', name: 'Admin', is_system: true },
      { id: 'g-everyone', name: 'Everyone', is_system: true },
    ]),
  )
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PAGE] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

const register = () => screen.getByRole('button', { name: 'Register source' })

describe('McpSourceBuilderRoute', () => {
  it('checks the connection, lists the tools and names the source from the host', async () => {
    mount({
      'POST /api/admin/mcp-sources/preview-introspect': () =>
        json({
          tools: [{ name: 'list_issues', description: 'List issues', read_only: true }],
        }),
    })
    await screen.findByRole('textbox', { name: /Endpoint URL/ })
    expect(register()).toHaveAttribute('aria-disabled', 'true')
    fireEvent.change(screen.getByRole('textbox', { name: /Endpoint URL/ }), {
      target: { value: 'https://mcp.example.com' },
    })
    await userEvent.click(screen.getByRole('button', { name: 'Check connection' }))
    expect(await screen.findByRole('checkbox', { name: 'Enable list_issues' })).toBeInTheDocument()
    const introspect = calls.find((call) => call.path.endsWith('/preview-introspect'))
    expect(introspect?.body).toMatchObject({ url: 'https://mcp.example.com' })
    await waitFor(() => expect(screen.getByRole('textbox', { name: /^Name/ })).not.toHaveValue(''))
  })

  it('keeps Register disabled while the name is not an identifier', async () => {
    mount({
      'POST /api/admin/mcp-sources/preview-introspect': () => json({ tools: [] }),
    })
    await screen.findByRole('textbox', { name: /Endpoint URL/ })
    fireEvent.change(screen.getByRole('textbox', { name: /Endpoint URL/ }), {
      target: { value: 'https://mcp.example.com' },
    })
    await userEvent.click(screen.getByRole('button', { name: 'Check connection' }))
    await screen.findByRole('button', { name: 'Check again' })
    fireEvent.change(screen.getByRole('textbox', { name: /^Name/ }), {
      target: { value: '1 bad name' },
    })
    expect(register()).toHaveAttribute('aria-disabled', 'true')
    fireEvent.change(screen.getByRole('textbox', { name: /^Name/ }), {
      target: { value: 'acme_crm' },
    })
    await waitFor(() => expect(register()).toBeEnabled())
  })

  it('keeps a half-built source across a reload, like the Jinja builder', async () => {
    const first = mount()
    const url = await screen.findByRole('textbox', { name: /Endpoint URL/ })
    fireEvent.change(url, { target: { value: 'https://mcp.example.com' } })
    fireEvent.change(screen.getByRole('textbox', { name: /^Name/ }), {
      target: { value: 'acme_crm' },
    })
    await waitFor(() =>
      expect(window.localStorage.getItem('agnes_mcp_builder_draft_v1')).toContain('acme_crm'),
    )
    first.unmount()
    mount()
    expect(await screen.findByRole('textbox', { name: /Endpoint URL/ })).toHaveValue(
      'https://mcp.example.com',
    )
    expect(screen.getByRole('textbox', { name: /^Name/ })).toHaveValue('acme_crm')
  })
})
