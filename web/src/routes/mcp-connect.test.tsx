import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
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
      icon_url: '/static/img/tools/claude-code.ico?v=1',
    },
    {
      id: 'cursor',
      label: 'Cursor',
      language: 'json',
      snippet: `{\n  "mcpServers": {\n    "agnes": {\n      "url": "${ENDPOINT}",\n      "headers": {\n        "Authorization": "Bearer <your-token>"\n      }\n    }\n  }\n}`,
      hint: 'File: `~/.cursor/mcp.json`',
      icon_url: null,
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
  it('renders one tab per editor with the placeholder where the token goes', async () => {
    mount()
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Connect your editor' }),
    ).toBeTruthy()
    expect(
      screen.getByText(
        'Connect Claude Code, Cursor or any MCP editor to Acme Data Analyst — no browser sign-in.',
      ),
    ).toBeTruthy()
    expect(screen.getAllByRole('tab')).toEqual([
      screen.getByRole('tab', { name: 'Claude Code' }),
      screen.getByRole('tab', { name: 'Cursor' }),
    ])
    expect(screen.getByRole('tab', { name: 'Claude Code' }).getAttribute('aria-selected')).toBe(
      'true',
    )
    expect(screen.getByRole('tab', { name: 'Claude Code' }).querySelector('img')?.src).toContain(
      '/static/img/tools/claude-code.ico',
    )
    const panel = screen.getByRole('tabpanel')
    expect(panel.textContent).toContain(ENDPOINT)
    expect(panel.textContent).toContain('Bearer <your-token>')
    expect(screen.getByRole('heading', { level: 2, name: 'Any other MCP editor' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Generate connector token' })).toBeTruthy()
  })

  it('switches the snippet with the editor tab', async () => {
    mount()
    const cursor = await screen.findByRole('tab', { name: 'Cursor' })
    fireEvent.mouseDown(cursor)
    expect(cursor.getAttribute('aria-selected')).toBe('true')
    expect(screen.getByRole('tabpanel').textContent).toContain('"mcpServers"')
    expect(screen.getByText('~/.cursor/mcp.json').tagName).toBe('CODE')
  })

  it('masks the issued token, reveals it on request and copies the real value', async () => {
    const writeText = vi.fn(() => Promise.resolve())
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    const issued = vi.fn(() =>
      json({ token: 'pat-issued-123', base_url: '', expires_at: '2027-10-07' }),
    )
    mount({ 'POST /api/mcp-connect/token': issued })
    fireEvent.click(await screen.findByRole('button', { name: 'Generate connector token' }))
    expect(await screen.findByText(/the token won't be shown again/)).toBeTruthy()
    expect(issued).toHaveBeenCalledTimes(1)
    const panel = screen.getByRole('tabpanel')
    expect(panel.textContent).not.toContain('<your-token>')
    expect(panel.textContent).not.toContain('pat-issued-123')
    fireEvent.click(screen.getByRole('button', { name: 'Show value' }))
    expect(panel.textContent).toContain('Bearer pat-issued-123')
    fireEvent.click(screen.getByRole('button', { name: 'Claude Code config' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1))
    expect(writeText.mock.calls[0]).toEqual([
      CONFIG.editors[0]!.snippet.replace('<your-token>', 'pat-issued-123'),
    ])
    expect(screen.getByRole('button', { name: 'Regenerate token' })).toBeTruthy()
  })

  it('reports a failed token request and keeps the placeholder', async () => {
    mount({
      'POST /api/mcp-connect/token': () => json({ detail: 'session required' }, 403),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Generate connector token' }))
    expect(await screen.findByText(/Could not generate a token/)).toBeTruthy()
    expect(screen.getByRole('tabpanel').textContent).toContain('Bearer <your-token>')
  })

  it('keeps the issued token in the snippets when regenerating fails', async () => {
    let calls = 0
    mount({
      'POST /api/mcp-connect/token': () =>
        ++calls === 1
          ? json({ token: 'pat-issued-123', base_url: '', expires_at: '2027-10-07' })
          : json({ detail: 'unavailable' }, 503),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Generate connector token' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Regenerate token' }))
    expect(await screen.findByText(/Could not generate a token/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Show value' }))
    expect(screen.getByRole('tabpanel').textContent).toContain('Bearer pat-issued-123')
  })

  it('says the page is off when the instance disables it', async () => {
    mount({ 'GET /api/mcp-connect': () => json({ detail: 'mcp_connector_ui_disabled' }, 404) })
    expect(
      await screen.findByText('Connecting an editor is turned off on this instance.'),
    ).toBeTruthy()
  })

  it('shows a failure for a server error', async () => {
    mount({ 'GET /api/mcp-connect': () => json({ detail: 'boom' }, 500) })
    expect(await screen.findByText(/Couldn't load the editor setup\./)).toBeTruthy()
  })
})
