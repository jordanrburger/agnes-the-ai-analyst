import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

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
    const handler =
      handlers.get(`${req.method} ${url.pathname}${url.search}`) ??
      handlers.get(`${req.method} ${url.pathname}`)
    if (!handler)
      return json({ detail: `unhandled ${req.method} ${url.pathname}${url.search}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const THRESHOLDS = {
  min_description_chars: 72,
  min_command_description_chars: 31,
  min_distinct_words: 6,
  min_body_chars: 240,
}

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/store/guardrails', () => json(THRESHOLDS))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const route = '/store/examples'
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Acme Data Analyst', brand_short: 'Acme' },
    route,
    routes: [{ path: '/store/examples', spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [route] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('/store/examples', () => {
  it('renders the header with a way back to the upload page', async () => {
    mount()
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Submission examples' }),
    ).toBeTruthy()
    expect(screen.getByText(/needs a description that names the trigger condition/)).toBeTruthy()
    const back = screen.getByText('Back to upload', { selector: '.page-header__back' })
    expect(back.closest('a')?.getAttribute('href')).toBe('/store/new')
    expect(screen.getByRole('link', { name: '← Back to upload' }).getAttribute('href')).toBe(
      '/store/new',
    )
  })

  it('gives every component section the anchor the guardrail findings link to', async () => {
    mount()
    await screen.findByRole('heading', { level: 1, name: 'Submission examples' })
    for (const [name, id] of [
      ['Skill', 'skill'],
      ['Agent', 'agent'],
      ['Plugin', 'plugin'],
      ['Command', 'command'],
    ]) {
      expect(screen.getByRole('heading', { level: 2, name }).id).toBe(id)
    }
    expect(screen.getAllByRole('heading', { level: 3, name: 'Rejected' })).toHaveLength(4)
    expect(screen.getAllByRole('heading', { level: 3, name: 'Passes' })).toHaveLength(4)
  })

  it('fills the limits table and the explanations from the configured thresholds', async () => {
    mount()
    const table = await screen.findByRole('table')
    const rows = within(table).getAllByRole('row')
    expect(rows).toHaveLength(4)
    const row = (index: number) => within(rows[index] as HTMLElement)
    expect(row(1).getByText('72 chars')).toBeTruthy()
    expect(row(1).getByText(/6 distinct words/)).toBeTruthy()
    expect(row(2).getByText('31 chars')).toBeTruthy()
    expect(row(3).getByText('240 chars')).toBeTruthy()
    expect(screen.getByText(/description is 15 chars \(floor 72\)/)).toBeTruthy()
    expect(screen.getByText(/10 chars \(floor 31\), restates the name/)).toBeTruthy()
  })

  it('shows the rejected and passing examples as code', async () => {
    mount()
    await screen.findByRole('table')
    expect(screen.getByText(/description: A reviewer skill/).closest('pre')).toBeTruthy()
    expect(screen.getByText(/"description": "Tools for code review"/).closest('pre')).toBeTruthy()
  })

  it('shows a failure when the limits cannot be loaded', async () => {
    mount({ 'GET /api/store/guardrails': () => json({ detail: 'boom' }, 500) })
    expect(await screen.findByText('Failed to load the submission limits.')).toBeTruthy()
  })
})
