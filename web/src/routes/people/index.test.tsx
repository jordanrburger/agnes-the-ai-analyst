import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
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

const me: { body: unknown } = { body: undefined }

const ME = {
  email: 'ada@example.com',
  name: 'Ada',
  unit_path: ['Sales'],
  groups: [{ id: 'g1', label: 'Platform guild', origin: 'okta', unlisted: false }],
}

const requested: URL[] = []

const MEMBER = (email: string, name: string) => ({
  email,
  name,
  has_photo: false,
  in_directory: true,
  status: 'active',
  title: 'Analyst',
  unit: 'Sales',
  unit_path: ['Sales'],
})

const GROUP = (id: string, label: string, members: ReturnType<typeof MEMBER>[]) => ({
  id,
  label,
  name: label,
  origin: 'okta',
  unlisted: false,
  member_count: members.length,
  members: { data: members, has_more: false, next_cursor: null, total: members.length },
})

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
  requested.length = 0
  search.body = SEARCH
  me.body = ME
  vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
    const raw = input instanceof Request ? input.url : String(input)
    const url = new URL(raw, 'http://localhost')
    requested.push(url)
    if (url.pathname === '/api/directory/units') return json(UNITS)
    if (url.pathname === '/api/directory/person') return json(me.body)
    if (url.pathname === '/api/directory/groups/g3')
      return json({
        ...GROUP('g3', 'Everyone in Sales', [MEMBER('cy@example.com', 'Cy Group')]),
        member_count: 3214,
        members: {
          data: [MEMBER('cy@example.com', 'Cy Group')],
          has_more: false,
          next_cursor: null,
          total: 3214,
        },
      })
    if (url.pathname === '/api/directory/groups/g1')
      return json(
        GROUP('g1', 'Platform guild', [
          MEMBER('ana@example.com', 'Ana Group'),
          MEMBER('ben@example.com', 'Ben Group'),
        ]),
      )
    if (url.pathname === '/api/directory/groups/g2')
      return json(GROUP('g2', 'CS leads', [MEMBER('ben@example.com', 'Ben Group')]))
    if (url.pathname === '/api/directory/groups')
      return json({ data: [], has_more: false, next_cursor: null, total: 0 })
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

describe('the People toolbar', () => {
  it('shows one search, Who and Highlight, and no views row', async () => {
    mount('/people?view=chart&who=mine')
    expect(
      await screen.findByRole('combobox', { name: 'Find a person, unit or group' }),
    ).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Who: My unit' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Highlight: Nothing' })).toBeTruthy()
    expect(document.querySelector('.view-tabs')).toBeNull()
  })

  it('reads an old group link as a Highlight', async () => {
    mount('/people?view=chart&group=leads')
    expect(await screen.findByRole('button', { name: 'Highlight: Leads' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Who: Whole company' })).toBeTruthy()
    await waitFor(() =>
      expect(
        requested.some(
          (url) =>
            url.pathname === '/api/directory/reporting-lines' &&
            url.searchParams.get('highlight') === 'leads',
        ),
      ).toBe(true),
    )
  })

  it('keeps the same toolbar in the same place when the tab changes', async () => {
    mount('/people?view=chart')
    const find = await screen.findByRole('combobox', { name: 'Find a person, unit or group' })
    const strip = find.closest('.index-toolbar')?.previousElementSibling
    expect(strip).toBeTruthy()
    fireEvent.click(screen.getByText('List'))
    await waitFor(() =>
      expect(requested.some((url) => url.pathname === '/api/directory/people')).toBe(true),
    )
    const after = screen.getByRole('combobox', { name: 'Find a person, unit or group' })
    expect(after).toBe(find)
    expect(after.closest('.index-toolbar')?.previousElementSibling).toBe(strip)
  })
})

describe('the List highlighted', () => {
  it('asks the directory for the highlighted view and the unit it is narrowed to', async () => {
    mount('/people?view=list&who=unit&unit=Sales&hl=leads')
    await waitFor(() =>
      expect(
        requested.some(
          (url) =>
            url.pathname === '/api/directory/people' &&
            url.searchParams.get('view') === 'leads' &&
            url.searchParams.get('unit') === 'Sales',
        ),
      ).toBe(true),
    )
  })

  it('lists only the members of the coloured groups, with the legend beside the table', async () => {
    mount('/people?view=list&hl=groups&groups=g1%2Cg2')
    expect(await screen.findByText('Ana Group')).toBeTruthy()
    expect(screen.getByText('Ben Group')).toBeTruthy()
    expect(screen.getByRole('columnheader', { name: 'Groups' })).toBeTruthy()
    expect(screen.getByText('Platform guild, CS leads')).toBeTruthy()
    const legend = screen.getByRole('complementary', { name: 'Groups in the list' })
    expect(legend.closest('.index-beside__aside')).toBeTruthy()
    expect(within(legend).getByText('Platform guild ∩ CS leads · 1')).toBeTruthy()
    expect(requested.some((url) => url.pathname === '/api/directory/people')).toBe(false)
  })

  it('colours the reader’s own groups when the address names none, and never guesses others', async () => {
    mount('/people?view=list&hl=groups')
    expect(await screen.findByText('Ana Group')).toBeTruthy()
    expect(screen.getByRole('switch', { name: /^Platform guild/ })).toBeChecked()
    expect(requested.some((url) => url.pathname === '/api/directory/groups')).toBe(false)
  })

  it('says the reader is in no groups yet and colours nothing', async () => {
    me.body = { ...ME, groups: [] }
    mount('/people?view=list&hl=groups')
    expect(
      await screen.findByText('You are in no groups yet. Add a group to colour its members.'),
    ).toBeTruthy()
    expect(requested.some((url) => url.pathname.startsWith('/api/directory/groups'))).toBe(false)
  })

  it('says when a group has more members than were loaded', async () => {
    mount('/people?view=list&hl=groups&groups=g3')
    expect(await screen.findByText(/first 1 of 3,214 members/)).toBeTruthy()
    expect(screen.getByText('Cy Group')).toBeTruthy()
    expect(screen.getByText('1+')).toBeTruthy()
  })

  it('shows the no-unit state for Groups on My unit when the reader has no unit', async () => {
    me.body = { ...ME, unit_path: null }
    mount('/people?view=list&who=mine&hl=groups&groups=g1')
    expect(await screen.findByText('No unit to show')).toBeTruthy()
    expect(screen.queryByText('Ana Group')).toBeNull()
    expect(screen.getByRole('button', { name: 'Show the whole company' })).toBeTruthy()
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
    mount('/people?view=list&who=unit&unit=%21outside')
    expect(await screen.findByText('Outside Person')).toBeTruthy()
    expect(screen.queryByText('Inside Person')).toBeNull()
    expect(screen.getByRole('link', { name: /Outside Person/ }).getAttribute('href')).toBe(
      '/people?view=list&who=unit&unit=%21outside&person=out%40x.test',
    )
  })
})
