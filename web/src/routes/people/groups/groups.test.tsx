import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

const requests: URL[] = []
const state: { detail: () => Response } = { detail: () => json({}) }

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const LIST = {
  data: [
    {
      id: 'g1',
      name: 'sales-emea',
      label: 'Sales EMEA',
      origin: 'okta',
      description: 'Everyone selling in EMEA',
      member_count: 3,
      unlisted: false,
    },
  ],
  has_more: false,
  next_cursor: null,
  total: 1,
}

const member = (email: string, extra: Record<string, unknown> = {}) => ({
  email,
  name: null,
  title: null,
  unit: null,
  unit_path: null,
  in_directory: true,
  status: 'active',
  has_photo: false,
  user_id: null,
  ...extra,
})

function detail(more: boolean) {
  return {
    id: 'g1',
    name: 'finance',
    label: 'Finance',
    origin: 'google',
    description: 'The finance team',
    member_count: 2,
    unlisted: true,
    members: {
      data: [
        member('ada@test.com', { name: 'Ada', unit: 'Finance', unit_path: ['Finance'] }),
        member('analyst@test.com', { in_directory: false }),
      ],
      has_more: more,
      next_cursor: more ? 'c2' : null,
      total: 3,
    },
  }
}

beforeEach(() => {
  requests.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
    const raw = input instanceof Request ? input.url : String(input)
    const url = new URL(raw, 'http://localhost')
    requests.push(url)
    if (url.pathname === '/api/directory/groups') return json(LIST)
    if (url.pathname === '/api/directory/groups/g1') return state.detail()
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
    user: { id: '1', email: 'ada@test.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/people/groups',
    routes: [
      { path: '/people/groups', spa: true },
      { path: '/people/groups/{id}', spa: true },
    ],
    flags: { guards: { people: true, directory: true }, not_found: [], access: {} },
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [url] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('the Groups pages', () => {
  it('lists the groups with their source and size', async () => {
    mount('/people/groups')
    const link = await screen.findByRole('link', { name: 'Sales EMEA' })
    expect(link).toHaveAttribute('href', '/people/groups/g1')
    expect(screen.getByText('Okta')).toBeInTheDocument()
    expect(screen.getByText('3 people')).toBeInTheDocument()
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search groups' }), {
      target: { value: 'sales' },
    })
    await waitFor(() =>
      expect(requests.some((url) => url.searchParams.get('q') === 'sales')).toBe(true),
    )
  })

  it("shows a group's members and the way to the chart", async () => {
    state.detail = () => json(detail(true))
    mount('/people/groups/g1')
    expect(await screen.findByRole('heading', { level: 1, name: /^Finance/ })).toBeInTheDocument()
    expect(screen.getByText('Unlisted')).toBeInTheDocument()
    const row = screen.getByRole('link', { name: 'analyst@test.com' })
    expect(row).toHaveAttribute('href', '/people/analyst%40test.com')
    expect(screen.getByText('Not in the directory')).toBeInTheDocument()
    const chart = screen.getByRole('link', { name: 'Show on the org chart' })
    const href = new URL(chart.getAttribute('href') ?? '', 'http://localhost')
    expect(href.pathname).toBe('/people')
    expect(Object.fromEntries(href.searchParams)).toEqual({
      view: 'chart',
      group: 'access_group',
      access_group: 'g1',
    })
    fireEvent.click(screen.getByRole('button', { name: /load more/i }))
    await waitFor(() =>
      expect(requests.some((url) => url.searchParams.get('cursor') === 'c2')).toBe(true),
    )
  })

  it('says plainly when the group is not shown', async () => {
    state.detail = () => json({ detail: { error: 'people_group_not_found' } }, 404)
    mount('/people/groups/g1')
    expect(await screen.findByText('This group is not shown in People.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'All groups' })).toHaveAttribute(
      'href',
      '/people/groups',
    )
    expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull()
  })
})
