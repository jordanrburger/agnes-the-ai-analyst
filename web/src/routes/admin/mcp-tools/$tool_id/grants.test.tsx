import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../../api/client'
import type { Bootstrap } from '../../../../bootstrap'
import { createAppRouter } from '../../../../router'

const PILOT = '/admin/mcp-tools/tool1/grants'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown }[] = []
const toasts: string[] = []

async function toasted(msg: string) {
  await waitFor(() => expect(toasts).toContain(msg))
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  toasts.length = 0
  vi.stubGlobal('appToast', (opts: { msg: string }) => {
    toasts.push(opts.msg)
  })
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

const TOOL = {
  tool_id: 'tool1',
  source_id: 'src1',
  original_name: 'do_thing',
  exposed_name: 'do_thing',
  mode: 'passthrough',
  description: 'does the thing',
  mutating: false,
  pii_fields: [],
  enabled: true,
  grants: ['g1'],
  grant_rows: [{ group_id: 'g1', allow_mutating: false }],
}

const GROUPS = [
  {
    id: 'g1',
    name: 'Analysts',
    description: 'Data analysts',
    origin: 'custom',
    is_system: false,
    is_google_managed: false,
    member_count: 3,
    grant_count: 1,
  },
  {
    id: 'g2',
    name: 'Admins',
    description: 'System admins',
    origin: 'system',
    is_system: true,
    is_google_managed: false,
    member_count: 1,
    grant_count: 5,
  },
]

function rowOf(name: string) {
  return screen.getByText(name).closest('tr') as HTMLElement
}

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/admin/mcp-tools/tool1', () => json(TOOL))
  handlers.set('GET /api/admin/groups', () => json(GROUPS))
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
    routes: [{ path: '/admin/mcp-tools/{tool_id}/grants', spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PILOT] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('MCPToolGrantsPage', () => {
  it('renders the tool summary and one row per group', async () => {
    mount()
    await screen.findByText('Analysts')
    expect(screen.getByText('Admins')).toBeInTheDocument()
    expect(screen.getAllByText('do_thing').length).toBeGreaterThan(0)
    expect(screen.getByText('1 of 2 granted')).toBeInTheDocument()
  })

  it('checks the box for an already-granted group only', async () => {
    mount()
    await screen.findByText('Analysts')
    expect(within(rowOf('Analysts')).getByRole('checkbox')).toBeChecked()
    expect(within(rowOf('Admins')).getByRole('checkbox')).not.toBeChecked()
  })

  it('grants a group with no confirmation', async () => {
    mount({
      'POST /api/admin/mcp-tools/tool1/grants': () =>
        json({ granted: true, tool_id: 'tool1', group_id: 'g2', allow_mutating: false }),
      'GET /api/admin/mcp-tools/tool1': (() => {
        let n = 0
        return () => {
          n += 1
          if (n === 1) return json(TOOL)
          return json({
            ...TOOL,
            grant_rows: [...TOOL.grant_rows, { group_id: 'g2', allow_mutating: false }],
          })
        }
      })(),
    })
    await screen.findByText('Analysts')
    await userEvent.click(within(rowOf('Admins')).getByRole('checkbox'))
    await toasted('Grant added')
    const post = calls.find(
      (c) => c.method === 'POST' && c.path === '/api/admin/mcp-tools/tool1/grants',
    )
    expect(post?.body).toEqual({ group_id: 'g2' })
  })

  it('confirms before revoking a grant', async () => {
    mount({
      'DELETE /api/admin/mcp-tools/tool1/grants/g1': () => new Response(null, { status: 204 }),
    })
    await screen.findByText('Analysts')
    await userEvent.click(within(rowOf('Analysts')).getByRole('checkbox'))
    expect(screen.getByText('"Analysts" will lose access to this tool.')).toBeInTheDocument()
    const dialog = screen.getByRole('dialog', { name: 'Revoke tool grant?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Revoke' }))
    await toasted('Grant removed')
    expect(
      calls.some((c) => c.method === 'DELETE' && c.path === '/api/admin/mcp-tools/tool1/grants/g1'),
    ).toBe(true)
  })

  it('toggles a grant when the click lands on the row instead of the checkbox', async () => {
    mount({
      'POST /api/admin/mcp-tools/tool1/grants': () =>
        json({ granted: true, tool_id: 'tool1', group_id: 'g2', allow_mutating: false }),
    })
    await screen.findByText('Analysts')
    await userEvent.click(screen.getByText('Admins'))
    await toasted('Grant added')
  })

  it('ignores row clicks while that row has a write pending', async () => {
    let release: (r: Response) => void = () => {}
    mount({
      'POST /api/admin/mcp-tools/tool1/grants': () =>
        new Promise<Response>((resolve) => {
          release = resolve
        }),
    })
    await screen.findByText('Analysts')
    await userEvent.click(screen.getByText('Admins'))
    await userEvent.click(screen.getByText('Admins'))
    release(json({ granted: true, tool_id: 'tool1', group_id: 'g2', allow_mutating: false }))
    await toasted('Grant added')
    const posts = calls.filter(
      (c) => c.method === 'POST' && c.path === '/api/admin/mcp-tools/tool1/grants',
    )
    expect(posts).toHaveLength(1)
  })

  it('hides the mutating opt-in for a read-only tool', async () => {
    mount()
    await screen.findByText('Analysts')
    expect(screen.queryByText('Can run mutating calls')).toBeNull()
  })

  it('opts a granted group into a mutating tool', async () => {
    const mutatingTool = { ...TOOL, mutating: true }
    mount({
      'GET /api/admin/mcp-tools/tool1': () => json(mutatingTool),
      'POST /api/admin/mcp-tools/tool1/grants': () =>
        json({ granted: true, tool_id: 'tool1', group_id: 'g1', allow_mutating: true }),
    })
    await screen.findByText('Analysts')
    expect(screen.getByText('Can run mutating calls')).toBeInTheDocument()
    expect(
      within(rowOf('Admins')).getByRole('checkbox', {
        name: 'Allow Admins to run mutating calls',
      }),
    ).toBeDisabled()
    await userEvent.click(
      within(rowOf('Analysts')).getByRole('checkbox', {
        name: 'Allow Analysts to run mutating calls',
      }),
    )
    await toasted('Mutating calls allowed')
    const post = calls.find(
      (c) => c.method === 'POST' && c.path === '/api/admin/mcp-tools/tool1/grants',
    )
    expect(post?.body).toEqual({ group_id: 'g1', allow_mutating: true })
  })

  it('shows the stored mutating opt-in and clears it', async () => {
    const mutatingTool = {
      ...TOOL,
      mutating: true,
      grant_rows: [{ group_id: 'g1', allow_mutating: true }],
    }
    mount({
      'GET /api/admin/mcp-tools/tool1': () => json(mutatingTool),
      'POST /api/admin/mcp-tools/tool1/grants': () =>
        json({ granted: true, tool_id: 'tool1', group_id: 'g1', allow_mutating: false }),
    })
    await screen.findByText('Analysts')
    const box = within(rowOf('Analysts')).getByRole('checkbox', {
      name: 'Allow Analysts to run mutating calls',
    })
    expect(box).toBeChecked()
    await userEvent.click(box)
    await toasted('Mutating calls revoked')
    const post = calls.find(
      (c) => c.method === 'POST' && c.path === '/api/admin/mcp-tools/tool1/grants',
    )
    expect(post?.body).toEqual({ group_id: 'g1', allow_mutating: false })
  })

  it('filters groups by name or description', async () => {
    mount()
    await screen.findByText('Analysts')
    await userEvent.type(screen.getByLabelText('Filter groups'), 'admins')
    expect(screen.queryByText('Analysts')).toBeNull()
    expect(screen.getByText('Admins')).toBeInTheDocument()
  })

  it('links back to the tool source', async () => {
    mount()
    await screen.findByText('Analysts')
    expect(screen.getByRole('link', { name: 'Back to source' })).toHaveAttribute(
      'href',
      '/admin/mcp-sources/src1',
    )
  })

  it('reports a failed grant with the server detail', async () => {
    mount({
      'POST /api/admin/mcp-tools/tool1/grants': () => json({ detail: 'boom' }, 400),
    })
    await screen.findByText('Analysts')
    await userEvent.click(within(rowOf('Admins')).getByRole('checkbox'))
    await toasted('Update failed: boom')
  })
})
