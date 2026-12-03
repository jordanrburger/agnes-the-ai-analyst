import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { createQueryClient, reloadQueriesWhenServerIsBack } from '../../api/queryClient'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PATH = '/me/activity'
const calls: { path: string; query: URLSearchParams }[] = []

type Reply = (url: URL) => unknown

function stubFetch(reply: Reply) {
  vi.stubGlobal('fetch', (input: RequestInfo | URL) => {
    const target = typeof input === 'string' ? new URL(input, 'http://localhost').href : input
    const url = new URL(new Request(target).url)
    calls.push({ path: url.pathname, query: url.searchParams })
    const body = reply(url)
    if (body === undefined) return new Promise<Response>(() => {})
    const status = body === null ? 500 : 200
    return Promise.resolve(
      new Response(JSON.stringify(body ?? {}), {
        status,
        headers: { 'content-type': 'application/json' },
      }),
    )
  })
}

beforeEach(() => {
  calls.length = 0
  stubFetch(() => undefined)
})
afterEach(() => {
  vi.unstubAllGlobals()
})

function mount(entry: string, client?: QueryClient) {
  const queryClient =
    client ??
    new QueryClient({
      defaultOptions: { queries: { retry: false, retryDelay: 0 }, mutations: { retry: false } },
    })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PATH,
    routes: [{ path: PATH, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return { router, queryClient }
}

const requested = (path: string, days: string) =>
  calls.filter((c) => c.path === path && c.query.get('days') === days)

describe('Activity page', () => {
  it('shows the page and starts tokens and sessions while the summary is still pending', async () => {
    mount(PATH)
    expect(await screen.findByRole('heading', { name: 'Activity center' })).toBeInTheDocument()
    await waitFor(() => {
      expect(requested('/api/me/stats/tokens', '30').length).toBeGreaterThan(0)
      expect(requested('/api/me/stats/sessions', '30').length).toBeGreaterThan(0)
    })
  })

  it('requests the first sync page once', async () => {
    mount(`${PATH}?view=sync`)
    await waitFor(() => expect(requested('/api/me/stats/sync', '30')).toHaveLength(1))
  })

  it.each([
    ['a connection failure', () => Promise.reject(new TypeError('Failed to fetch'))],
    ['a 503 proxy page', () => Promise.resolve(new Response('upstream down', { status: 503 }))],
  ])(
    'shows Try again after one retry of %s, keeps it, and retries on click',
    async (_name, fail) => {
      vi.stubGlobal('fetch', (input: RequestInfo | URL) => {
        const target = typeof input === 'string' ? new URL(input, 'http://localhost').href : input
        const url = new URL(new Request(target).url)
        calls.push({ path: url.pathname, query: url.searchParams })
        if (url.pathname.endsWith('/version'))
          return Promise.resolve(new Response('{}', { status: 200 }))
        if (/\/(summary|tokens|sessions)$/.test(url.pathname)) return fail()
        return new Promise<Response>(() => {})
      })
      const client = createQueryClient()
      client.setDefaultOptions({
        queries: { ...client.getDefaultOptions().queries, retryDelay: 0 },
      })
      const stop = reloadQueriesWhenServerIsBack(client)
      mount(PATH, client)
      const summary = () => requested('/api/me/stats/summary', '30')
      const buttons = () => screen.queryAllByRole('button', { name: /try again/i })
      await waitFor(() => expect(buttons().length).toBeGreaterThanOrEqual(5))
      const shown = buttons().length
      for (const path of ['summary', 'tokens', 'sessions'])
        expect(requested(`/api/me/stats/${path}`, '30')).toHaveLength(2)
      await new Promise((resolve) => setTimeout(resolve, 300))
      for (const path of ['summary', 'tokens', 'sessions'])
        expect(requested(`/api/me/stats/${path}`, '30')).toHaveLength(2)
      expect(buttons()).toHaveLength(shown)
      fireEvent.click(buttons()[0] as HTMLElement)
      await waitFor(() => expect(summary().length).toBeGreaterThanOrEqual(3))
      stop()
    },
  )
})
