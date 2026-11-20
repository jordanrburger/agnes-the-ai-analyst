import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const UNITS = {
  units: [
    {
      name: 'Data Platform',
      unit_path: ['Data Platform'],
      member_count: 3,
      agent_count: 0,
      children: [],
    },
    { name: 'Sales', unit_path: ['Sales'], member_count: 2, agent_count: 0, children: [] },
  ],
}

const search: { body: unknown } = { body: undefined }

const SEARCH = {
  data: [],
  has_more: false,
  next_cursor: null,
  total: 0,
  directory_empty: false,
  view_unavailable: null,
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  localStorage.clear()
  search.body = SEARCH
  vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
    const raw = input instanceof Request ? input.url : String(input)
    const url = new URL(raw, 'http://localhost')
    if (url.pathname === '/api/directory/units') return json(UNITS)
    if (url.pathname === '/api/directory/people') return json(search.body)
    if (url.pathname === '/api/directory/reporting-lines')
      return json({
        nodes: [
          {
            id: 'person:ada@example.com',
            kind: 'person',
            name: 'Ada',
            email: 'ada@example.com',
            parent_id: null,
            root_reason: 'no_manager',
            level: 0,
            children_count: 0,
            descendants_count: 0,
            children_included: true,
            status: 'active',
          },
        ],
        root_ids: ['person:ada@example.com'],
        roots_total: 1,
        focus_id: null,
        total: 1,
        outside_directory_count: 0,
        directory_empty: false,
        viewer_outside_directory: false,
        highlight_total: 0,
        highlight_revealed: 0,
      })
    return json({ detail: `unhandled ${url.pathname}` }, 500)
  })
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function mount(url: string) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/people',
    routes: [{ path: '/people', spa: true }],
    flags: { guards: { people: true, directory: true }, not_found: [], access: {} },
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [url] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('the People route', () => {
  it('titles the page People, names the tabs Org chart and List and sends Units to the list', async () => {
    mount('/people?view=units')
    expect(await screen.findByRole('heading', { level: 1, name: 'People' })).toBeInTheDocument()
    expect(screen.getByText('Org chart')).toBeInTheDocument()
    expect(screen.queryByText('Reporting lines')).toBeNull()
    expect(screen.queryByRole('searchbox', { name: 'Find a unit' })).toBeNull()
  })
})

describe('the chart views', () => {
  it('offers the Group view after Agents', async () => {
    mount('/people?view=chart')
    await screen.findByRole('link', { name: 'Group' })
    const tabs = within(document.querySelector('.view-tabs') as HTMLElement)
    const names = tabs
      .getAllByRole('link')
      .map((tab) => tab.getAttribute('aria-label') ?? tab.textContent)
    expect(names.indexOf('Group')).toBe(names.indexOf('Agents') + 1)
  })
})

describe('Not in the directory on the List', () => {
  it('lists only the accounts the directory does not know', async () => {
    const row = (key: string, name: string, inDirectory: boolean) => ({
      kind: 'person',
      key,
      email: key,
      name,
      in_directory: inDirectory,
      title: null,
      unit: null,
      unit_path: null,
      user_id: null,
      manager: null,
      accountable: null,
      under: null,
      responsibilities: [],
      matched_responsibility: null,
      agent_count: 0,
      agent: null,
      status: 'active',
    })
    search.body = {
      ...SEARCH,
      data: [row('in@x.test', 'Inside Person', true), row('out@x.test', 'Outside Person', false)],
      total: 2,
    }
    mount('/people?view=list&unit=%21outside')
    expect(await screen.findByText('Outside Person')).toBeTruthy()
    expect(screen.queryByText('Inside Person')).toBeNull()
    expect(screen.getByRole('link', { name: /Outside Person/ }).getAttribute('href')).toBe(
      '/people?view=list&unit=%21outside&person=out%40x.test',
    )
  })
})
