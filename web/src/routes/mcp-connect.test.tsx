import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen } from '@testing-library/react'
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
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const ENDPOINT = 'https://agnes.example.com/api/mcp/sse'
const CONFIG = {
  endpoint_url: ENDPOINT,
  token_placeholder: '<your-token>',
  editors: [
    {
      id: 'claude-code',
      label: 'Claude Code',
      language: 'bash',
      snippet: `claude mcp add --transport sse agnes ${ENDPOINT} \\\n  --header "Authorization: Bearer <your-token>"`,
      hint: 'Run in a terminal, then **restart Claude Code**.',
    },
    {
      id: 'cursor',
      label: 'Cursor',
      language: 'json',
      snippet: `{\n  "mcpServers": {\n    "agnes": {\n      "url": "${ENDPOINT}",\n      "headers": {\n        "Authorization": "Bearer <your-token>"\n      }\n    }\n  }\n}`,
      hint: 'File: `~/.cursor/mcp.json`',
    },
  ],
}

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/mcp-connect', () => json(CONFIG))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Acme Data Analyst', brand_short: 'Acme' },
    route: '/mcp-connect',
    routes: [{ path: '/mcp-connect', spa: true }],
  }
  const router = createAppRouter(
    bootstrap,
    api,
    createMemoryHistory({ initialEntries: ['/mcp-connect'] }),
  )
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('/mcp-connect', () => {
  it('renders one section per editor with the placeholder where the token goes', async () => {
    const { container } = mount()
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Connect your editor' }),
    ).toBeTruthy()
    expect(
      screen.getByText(
        'Connect Claude Code, Cursor or any MCP editor to Acme Data Analyst — no browser sign-in.',
      ),
    ).toBeTruthy()
    expect(screen.getByRole('heading', { level: 2, name: 'Claude Code' })).toBeTruthy()
    expect(screen.getByRole('heading', { level: 2, name: 'Cursor' })).toBeTruthy()
    expect(screen.getByText('~/.cursor/mcp.json').tagName).toBe('CODE')
    expect(container.textContent).toContain(ENDPOINT)
    expect(container.textContent).toContain('Bearer <your-token>')
    expect(screen.getByRole('button', { name: 'Generate connector token' })).toBeTruthy()
  })

  it('fills the issued token into every snippet and warns it is shown once', async () => {
    const issued = vi.fn(() =>
      json({ token: 'pat-issued-123', base_url: '', expires_at: '2027-10-07' }),
    )
    const { container } = mount({ 'POST /api/mcp-connect/token': issued })
    fireEvent.click(await screen.findByRole('button', { name: 'Generate connector token' }))
    expect(await screen.findByText(/the token won't be shown again/)).toBeTruthy()
    expect(issued).toHaveBeenCalledTimes(1)
    expect(container.textContent).not.toContain('<your-token>')
    expect(container.textContent?.match(/Bearer pat-issued-123/g)).toHaveLength(2)
    expect(screen.getByRole('button', { name: 'Regenerate token' })).toBeTruthy()
  })

  it('reports a failed token request and keeps the placeholder', async () => {
    const { container } = mount({
      'POST /api/mcp-connect/token': () => json({ detail: 'session required' }, 403),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Generate connector token' }))
    expect(await screen.findByText(/Could not generate a token/)).toBeTruthy()
    expect(container.textContent).toContain('Bearer <your-token>')
  })

  it('keeps the issued token in the snippets when regenerating fails', async () => {
    let calls = 0
    const { container } = mount({
      'POST /api/mcp-connect/token': () =>
        ++calls === 1
          ? json({ token: 'pat-issued-123', base_url: '', expires_at: '2027-10-07' })
          : json({ detail: 'unavailable' }, 503),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Generate connector token' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Regenerate token' }))
    expect(await screen.findByText(/Could not generate a token/)).toBeTruthy()
    expect(container.textContent?.match(/Bearer pat-issued-123/g)).toHaveLength(2)
  })

  it('says the page is off when the instance disables it', async () => {
    mount({ 'GET /api/mcp-connect': () => json({ detail: 'mcp_connector_ui_disabled' }, 404) })
    expect(
      await screen.findByText('Connecting an editor is turned off on this instance.'),
    ).toBeTruthy()
  })

  it('shows a failure for a server error', async () => {
    mount({ 'GET /api/mcp-connect': () => json({ detail: 'boom' }, 500) })
    expect(await screen.findByText('Failed to load editor setup.')).toBeTruthy()
  })
})
