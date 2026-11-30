import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

let response: () => Response

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    if (req.method === 'GET' && url.pathname === '/api/marketplace/format-guide') return response()
    return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

const GUIDE = {
  title: 'How to add Agnes-side info to your Curated Marketplace',
  markdown: [
    '> **This guide is for the Curated Marketplace channel only.**',
    '',
    '## Quickstart',
    '',
    'Add `marketplace-metadata.json`.',
    '',
    '## The schema',
    '',
    '```json',
    '{"version": 1}',
    '```',
    '',
    '| Field | Required |',
    '| --- | --- |',
    '| `version` | yes |',
  ].join('\n'),
}

function mount() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const route = '/marketplace/format-guide'
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Acme Data Analyst', brand_short: 'Acme' },
    route,
    routes: [{ path: route, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [route] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('/marketplace/format-guide', () => {
  it('renders the guide: title, back link, callout, sections, code and tables', async () => {
    response = () => json(GUIDE)
    const { container } = mount()
    expect(await screen.findByRole('heading', { level: 1, name: GUIDE.title })).toBeTruthy()
    const back = screen.getByText('Marketplace', { selector: '.page-header__back' })
    expect(back.closest('a')?.getAttribute('href')).toBe('/marketplace')
    expect(screen.getByText(/Curated Marketplace channel only/)).toBeTruthy()
    expect(screen.getByRole('heading', { level: 2, name: 'The schema' }).id).toBe('the-schema')
    expect(screen.getByText('marketplace-metadata.json').tagName).toBe('CODE')
    expect(container.querySelector('pre code')?.textContent).toContain('{"version": 1}')
    const table = screen.getByRole('table')
    expect(within(table).getByRole('columnheader', { name: 'Required' })).toBeTruthy()
    expect(within(table).getByRole('cell', { name: 'version' })).toBeTruthy()
  })

  it('lists the sections on this page', async () => {
    response = () => json(GUIDE)
    mount()
    const toc = await screen.findByRole('navigation', { name: 'On this page' })
    expect(within(toc).getByRole('link', { name: 'Quickstart' }).getAttribute('href')).toBe(
      '#quickstart',
    )
  })

  it('shows a failure for a server error', async () => {
    response = () => json({ detail: 'boom' }, 500)
    mount()
    expect(await screen.findByText(/Couldn't load the format guide\./)).toBeTruthy()
  })
})
