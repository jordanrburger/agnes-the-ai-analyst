import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from './api/client'
import type { Bootstrap } from './bootstrap'
import { createAppRouter } from './router'
import { handoff } from './routes/__root'

// The pilot: a screen the bundle has. Each case hands the router its own route
// list, so the served flag here is the test's, not web/spa-routes.json's.
const PILOT = '/admin/knowledge-digests'

beforeEach(() => {
  vi.stubGlobal(
    'fetch',
    async () =>
      new Response(JSON.stringify({ items: [] }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
  )
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function mountAt(path: string, routes: Bootstrap['routes'], extra: Partial<Bootstrap> = {}) {
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'tok',
    instance: { name: 'Agnes', brand: 'Agnes' },
    route: path,
    routes,
    ...extra,
  }
  const router = createAppRouter(
    bootstrap,
    createApiClient('tok', 'http://localhost'),
    createMemoryHistory({ initialEntries: [path] }),
  )
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('a feature switched off on the instance', () => {
  it('shows the calm off page in place of the screen', async () => {
    mountAt(PILOT, [{ path: PILOT, spa: true, guard: 'knowledge_digests' }], {
      flags: {
        guards: { knowledge_digests: false },
        not_found: [],
        access: {},
        off: {
          knowledge_digests: {
            name: 'Knowledge digests',
            what: 'Regular summaries.',
            setting_href: '/admin/server-config/knowledge#setting-x',
          },
        },
      },
    })
    expect(await screen.findByText('Knowledge digests isn’t turned on here')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Turn on' })).toHaveAttribute(
      'href',
      '/admin/server-config/knowledge#setting-x',
    )
    expect(screen.queryByRole('heading', { name: 'Knowledge digests' })).toBeNull()
  })
})

describe('the server’s route list decides what the bundle renders', () => {
  it('hands a spa: false path to the server even though the bundle has the screen', async () => {
    const go = vi.spyOn(handoff, 'go').mockImplementation(() => {})
    mountAt(PILOT, [{ path: PILOT, spa: false }])

    await waitFor(() => expect(go).toHaveBeenCalledWith(PILOT))
    expect(screen.queryByRole('heading', { name: 'Knowledge digests' })).toBeNull()
  })

  it('renders the screen once the server lists the path as a SPA route', async () => {
    const go = vi.spyOn(handoff, 'go').mockImplementation(() => {})
    mountAt(PILOT, [{ path: PILOT, spa: true }])

    expect(await screen.findByRole('heading', { name: 'Knowledge digests' })).toBeInTheDocument()
    expect(go).not.toHaveBeenCalled()
  })

  it('matches a parameterized route by template, not by exact string, so it never bounces to the server', () => {
    const go = vi.spyOn(handoff, 'go').mockImplementation(() => {})
    mountAt('/admin/data-packages/pkg_1', [
      { path: '/admin/data-packages/{package_id}', spa: true },
    ])

    // No file route exists yet for this path (it lands in Slice C), so the
    // router's own not-found still fires — but ServerGate's job is done the
    // moment it stops handing a listed SPA path back to the server.
    expect(go).not.toHaveBeenCalled()
  })

  it('hands a literal sibling of a parameterized route to the server, as the server would serve it', async () => {
    const go = vi.spyOn(handoff, 'go').mockImplementation(() => {})
    mountAt('/admin/data-packages/new', [
      {
        path: '/admin/data-packages/{package_id}',
        spa: true,
        literal_siblings: ['/admin/data-packages/new'],
      },
    ])

    await waitFor(() => expect(go).toHaveBeenCalledWith('/admin/data-packages/new'))
  })
})

describe('moving to another chrome', () => {
  it('loads the page from the server so the shell around it is that chrome’s', async () => {
    const go = vi.spyOn(handoff, 'go').mockImplementation(() => {})
    const bootstrap: Bootstrap = {
      user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
      csrf_token: 'tok',
      instance: { name: 'Agnes', brand: 'Agnes' },
      route: '/login',
      routes: [
        { path: '/login', spa: true, chrome: 'bare' },
        { path: PILOT, spa: true },
      ],
    }
    const router = createAppRouter(
      bootstrap,
      createApiClient('tok', 'http://localhost'),
      createMemoryHistory({ initialEntries: [PILOT] }),
    )
    render(
      <QueryClientProvider client={new QueryClient()}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(go).toHaveBeenCalledWith(PILOT))
  })
})

describe('a path the server answered with its not-found page', () => {
  it.each([
    ['/%2F%2Fevil.example.com', '///evil.example.com'],
    ['/%5Cevil.example.com', '/\\evil.example.com'],
    ['/%FF', '/\uFFFD'],
    ['/caf%C3%A9', '/café'],
    ['/%EF%BB%BFa', '/\uFEFFa'],
  ])('renders %s once instead of asking the server for it again', async (url, serverRoute) => {
    const go = vi.spyOn(handoff, 'go').mockImplementation(() => {})
    mountAt(url, [], { route: serverRoute, not_found: true })

    expect(await screen.findByText('This page doesn’t exist')).toBeInTheDocument()
    expect(go).not.toHaveBeenCalled()
  })
})
