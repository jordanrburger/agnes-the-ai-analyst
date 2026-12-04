import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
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

const me: { body: unknown; fails: boolean } = { body: undefined, fails: false }

const ME = {
  email: 'ada@example.com',
  name: 'Ada',
  unit_path: ['Sales'],
  groups: [{ id: 'g1', label: 'Platform guild', origin: 'okta', unlisted: false }],
}

const requested: URL[] = []

const lines: { match: boolean; outside: boolean; roots: number; peer: 'person' | 'agent' } = {
  match: false,
  outside: false,
  roots: 0,
  peer: 'person',
}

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
  lines.match = false
  lines.outside = false
  lines.roots = 0
  lines.peer = 'person'
  search.body = SEARCH
  me.body = ME
  me.fails = false
  vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
    const raw = input instanceof Request ? input.url : String(input)
    const url = new URL(raw, 'http://localhost')
    requested.push(url)
    if (url.pathname === '/api/directory/units') return json(UNITS)
    if (url.pathname === '/api/directory/person')
      return me.fails ? json({ detail: 'boom' }, 500) : json(me.body)
    if (url.pathname === '/api/directory/groups/g9')
      return json({ detail: { error: 'people_group_not_found', message: 'No such group.' } }, 404)
    if (url.pathname === '/api/directory/groups/g3')
      return json({
        ...GROUP('g3', 'Everyone in Sales', [MEMBER('cy@example.com', 'Cy Group')]),
        member_count: 3214,
        members: {
          data: [MEMBER('cy@example.com', 'Cy Group')],
          has_more: true,
          next_cursor: 'next',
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
    if (
      url.pathname === '/api/directory/reporting-lines' &&
      lines.outside &&
      url.searchParams.has('focus')
    )
      return json({
        nodes: [
          {
            id: 'person:ceo@example.com',
            kind: 'person',
            name: 'Cleo',
            email: 'ceo@example.com',
            parent_id: null,
            root_reason: 'no_manager',
            level: 0,
            children_count: 1,
            descendants_count: 1,
            children_included: false,
            status: 'active',
          },
        ],
        root_ids: ['person:ceo@example.com'],
        roots_total: 1,
        focus_id: null,
        total: 2,
        outside_directory_count: 1,
        directory_empty: false,
        viewer_outside_directory: true,
        highlight_total: 0,
        highlight_revealed: 0,
      })
    const asked = url.searchParams.get('focus')
    if (url.pathname === '/api/directory/reporting-lines' && lines.roots > 0 && asked)
      return json({
        nodes: [
          {
            id: `person:${asked}`,
            kind: 'person',
            name: asked,
            email: asked,
            parent_id: null,
            root_reason: 'no_manager',
            level: 0,
            children_count: 0,
            descendants_count: 0,
            children_included: true,
            status: 'active',
          },
          ...(lines.roots > 1
            ? [
                {
                  id: lines.peer === 'agent' ? 'agent:a1' : 'person:cy@example.com',
                  kind: lines.peer,
                  name: 'Cy',
                  email: lines.peer === 'agent' ? null : 'cy@example.com',
                  parent_id: null,
                  root_reason: 'no_manager',
                  level: 0,
                  children_count: 0,
                  descendants_count: 0,
                  children_included: true,
                  status: 'active',
                },
              ]
            : []),
        ],
        root_ids: [
          `person:${asked}`,
          ...(lines.roots > 1
            ? [lines.peer === 'agent' ? 'agent:a1' : 'person:cy@example.com']
            : []),
        ],
        roots_total: lines.roots,
        focus_id: `person:${asked}`,
        total: lines.roots,
        outside_directory_count: 0,
        directory_empty: false,
        viewer_outside_directory: false,
        highlight_total: 0,
        highlight_revealed: 0,
      })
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
            ...(lines.match && { highlight_match: true }),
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
  it('titles the page People, names the tabs Team, Whole tree and List and sends Units to the list', async () => {
    mount('/people?view=units')
    expect(await screen.findByRole('heading', { level: 1, name: 'People' })).toBeInTheDocument()
    expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
      'Team',
      'Whole tree',
      'List',
    ])
    expect(screen.getByRole('tab', { name: 'List' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByText('Reporting lines')).toBeNull()
    expect(screen.queryByRole('searchbox', { name: 'Find a unit' })).toBeNull()
  })

  it('selects the tab the address shows, and Team keeps what only the whole tree and the List show', async () => {
    mount('/people?view=chart&hl=leads')
    expect(await screen.findByRole('tab', { name: 'Whole tree' })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    expect(screen.getByRole('tab', { name: 'Team' })).toHaveAttribute(
      'href',
      '/people?view=chart&hl=leads&shape=team',
    )
    expect(screen.getByRole('tab', { name: 'List' })).toHaveAttribute(
      'href',
      '/people?view=list&hl=leads',
    )
    expect(screen.queryByRole('radiogroup', { name: 'Chart shape' })).toBeNull()
    cleanup()
    mount('/people?view=chart&who=mine')
    expect(await screen.findByRole('tab', { name: 'Team' })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    expect(screen.getByRole('tab', { name: 'Whole tree' })).toHaveAttribute(
      'href',
      '/people?view=chart&who=mine&shape=tree',
    )
  })
})

describe('the Team tab', () => {
  const teamCalls = () =>
    requested
      .filter((url) => url.pathname === '/api/directory/reporting-lines')
      .map((url) => url.searchParams.get('focus'))

  it('asks for the viewer’s own team, and for the top when the reporting lines do not hold the viewer', async () => {
    mount('/people?view=chart')
    await waitFor(() => expect(teamCalls()).toEqual(['ada@example.com']))
    cleanup()
    requested.length = 0
    lines.outside = true
    mount('/people?view=chart')
    await waitFor(() => expect(teamCalls()).toEqual(['ada@example.com', null]))
    expect(
      requested
        .filter((url) => url.pathname === '/api/directory/reporting-lines')
        .map((url) => url.searchParams.get('depth')),
    ).toEqual(['0', '1'])
    await waitFor(() => expect(document.querySelector('.org-team')).not.toBeNull())
    cleanup()
    requested.length = 0
    mount('/people?view=chart&focus=top')
    await waitFor(() => expect(teamCalls()).toEqual([null]))
  })

  it('offers Back to the top on a person at the top only while the company has other people at the top', async () => {
    lines.roots = 2
    mount('/people?view=chart&focus=bo@example.com')
    expect(await screen.findByRole('button', { name: 'Back to the top' })).toBeTruthy()
    cleanup()
    lines.peer = 'agent'
    mount('/people?view=chart&focus=bo@example.com')
    await waitFor(() => expect(document.querySelector('.org-team')).not.toBeNull())
    expect(screen.queryByRole('button', { name: 'Back to the top' })).toBeNull()
    cleanup()
    lines.roots = 1
    mount('/people?view=chart')
    await waitFor(() => expect(document.querySelector('.org-team')).not.toBeNull())
    expect(screen.queryByRole('button', { name: 'Back to the top' })).toBeNull()
  })
})

describe('the People toolbar', () => {
  it('shows one search and one Display that says what is applied', async () => {
    mount('/people?view=chart&shape=tree')
    expect(
      await screen.findByRole('combobox', { name: 'Find a person, unit or group' }),
    ).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Display · Whole company' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: /^(Who|Highlight)/ })).toBeNull()
    expect(screen.queryByRole('button', { name: 'My place' })).toBeNull()
  })

  it('reads an old group link as a highlight', async () => {
    mount('/people?view=chart&group=leads')
    expect(
      await screen.findByRole('button', { name: /^Display · Whole company · Leads/ }),
    ).toBeTruthy()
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
})

describe('the People Display', () => {
  it('lights up several switches together, each turning off on its own, and has no Nothing', async () => {
    mount('/people?view=chart&hl=leads')
    await userEvent.click(
      await screen.findByRole('button', { name: /^Display · Whole company · Leads/ }),
    )
    const light = await screen.findByRole('group', { name: 'Light up' })
    expect(within(light).queryByText('Nothing')).toBeNull()
    expect(within(light).getByRole('switch', { name: /^Leads/ })).toBeChecked()
    await userEvent.click(within(light).getByRole('switch', { name: /^Away/ }))
    expect(
      await screen.findByRole('button', { name: /^Display · Whole company · Leads, Away/ }),
    ).toBeTruthy()
    expect(within(light).getByRole('switch', { name: /^Leads/ })).toBeChecked()
    await userEvent.click(within(light).getByRole('switch', { name: /^Leads/ }))
    expect(
      await screen.findByRole('button', { name: /^Display · Whole company · Away/ }),
    ).toBeTruthy()
    await userEvent.click(within(light).getByRole('switch', { name: /^Away/ }))
    expect(await screen.findByRole('button', { name: 'Display · Whole company' })).toBeTruthy()
    expect(within(light).queryAllByRole('switch', { checked: true })).toEqual([])
  })

  it('offers on Team only what Team shows, and keeps a lit highlight for the other tabs', async () => {
    mount('/people?view=chart&who=mine&hl=leads&shape=team')
    expect(await screen.findByRole('tab', { name: 'Team' })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Display' }))
    const who = await screen.findByRole('group', { name: 'Who' })
    expect(within(who).getByRole('switch', { name: 'Include agents' })).toBeChecked()
    expect(within(who).queryByRole('radio')).toBeNull()
    expect(screen.queryByRole('group', { name: 'Light up' })).toBeNull()
    expect(screen.queryByRole('combobox', { name: 'Levels shown' })).toBeNull()
    expect(screen.getByRole('tab', { name: 'Whole tree' })).toHaveAttribute(
      'href',
      '/people?view=chart&who=mine&hl=leads&shape=tree',
    )
  })

  it('offers Levels shown on the whole tree only while nothing narrows or lights it', async () => {
    mount('/people?view=chart&shape=tree')
    await userEvent.click(await screen.findByRole('button', { name: /^Display · Whole company/ }))
    expect(await screen.findByRole('combobox', { name: 'Levels shown' })).toBeTruthy()
    await userEvent.click(screen.getByRole('radio', { name: 'My unit' }))
    await waitFor(() => expect(screen.queryByRole('combobox', { name: 'Levels shown' })).toBeNull())
    expect(screen.getByRole('tab', { name: 'Whole tree' })).toHaveAttribute('aria-selected', 'true')
  })

  it('picks a unit by typing its name under Who', async () => {
    mount('/people?view=chart&shape=tree')
    await userEvent.click(await screen.findByRole('button', { name: 'Display · Whole company' }))
    await userEvent.click(await screen.findByRole('radio', { name: 'A unit…' }))
    await userEvent.type(screen.getByRole('combobox', { name: 'Unit' }), 'sal')
    await userEvent.click(await screen.findByRole('option', { name: 'Sales' }))
    expect(await screen.findByRole('button', { name: /^Display · Sales/ })).toBeTruthy()
    expect(screen.getByRole('group', { name: 'Who' })).toBeTruthy()
  })

  it('keeps Display open while a group is added from it', async () => {
    mount('/people?view=list&hl=groups&groups=g1')
    await screen.findByText('Ana Group')
    await userEvent.click(screen.getByRole('button', { name: /^Display · Whole company · Groups/ }))
    await userEvent.click(await screen.findByRole('button', { name: 'Choose groups' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Add a group…' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add a group' })
    await userEvent.click(within(dialog).getByRole('searchbox'))
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Add a group' })).toBeNull())
    expect(screen.getByRole('group', { name: 'Groups to colour' })).toBeTruthy()
  })

  it('folds the groups under the Groups switch and opens them on request', async () => {
    mount('/people?view=list&hl=groups&groups=g1%2Cg2')
    await screen.findByText('Ana Group')
    await userEvent.click(screen.getByRole('button', { name: /^Display · Whole company · Groups/ }))
    expect(await screen.findByText('2 groups coloured')).toBeTruthy()
    expect(screen.queryByRole('group', { name: 'Groups to colour' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Choose groups' }))
    const groups = await screen.findByRole('group', { name: 'Groups to colour' })
    expect(within(groups).getByRole('switch', { name: /^Platform guild/ })).toBeChecked()
    expect(within(groups).getByRole('switch', { name: /^CS leads/ })).toBeChecked()
    expect(within(groups).getByRole('button', { name: 'Add a group…' })).toBeTruthy()
    expect(screen.queryByText(/∩/)).toBeNull()
    await userEvent.click(screen.getByRole('switch', { name: /^Groups/ }))
    await waitFor(() =>
      expect(screen.queryByRole('group', { name: 'Groups to colour' })).toBeNull(),
    )
  })

  it('lights a group’s members while its chip in the key is hovered', async () => {
    lines.match = true
    mount('/people?view=chart&hl=groups&groups=g1')
    const key = await screen.findByRole('list', { name: 'Coloured groups' })
    const ada = await screen.findByRole('treeitem', { name: /^Ada/ })
    await waitFor(() => expect(within(key).getByText('Platform guild')).toBeTruthy())
    expect(ada.closest('[data-muted]')).toBeNull()
    const chip = within(key).getByText('Platform guild')
    fireEvent.mouseEnter(chip)
    await waitFor(() =>
      expect(screen.getByRole('treeitem', { name: /^Ada/ }).closest('[data-muted]')).toBeTruthy(),
    )
    fireEvent.mouseLeave(chip)
    await waitFor(() =>
      expect(screen.getByRole('treeitem', { name: /^Ada/ }).closest('[data-muted]')).toBeNull(),
    )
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

  it('asks the directory for every lit view at once and says what each row is lit for', async () => {
    search.body = {
      ...SEARCH,
      data: [
        {
          kind: 'person',
          key: 'lea@x.test',
          email: 'lea@x.test',
          name: 'Lea Lead',
          in_directory: true,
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
          matched_views: ['leads', 'away'],
        },
      ],
      total: 1,
    }
    mount('/people?view=list&hl=leads,away')
    await waitFor(() =>
      expect(
        requested.some(
          (url) =>
            url.pathname === '/api/directory/people' &&
            url.searchParams.getAll('view').join(',') === 'leads,away',
        ),
      ).toBe(true),
    )
    expect(await screen.findByRole('columnheader', { name: 'Lit for' })).toBeTruthy()
    expect(screen.getByText('Leads, Away')).toBeTruthy()
  })

  it('asks the chart for every lit highlight at once', async () => {
    mount('/people?view=chart&hl=leads,away')
    await waitFor(() =>
      expect(
        requested.some(
          (url) =>
            url.pathname === '/api/directory/reporting-lines' &&
            url.searchParams.getAll('highlight').join(',') === 'leads,away',
        ),
      ).toBe(true),
    )
  })

  it('lists only the members of the coloured groups, with their key under the toolbar', async () => {
    mount('/people?view=list&hl=groups&groups=g1%2Cg2')
    expect(await screen.findByText('Ana Group')).toBeTruthy()
    expect(screen.getByText('Ben Group')).toBeTruthy()
    expect(screen.getByRole('columnheader', { name: 'Groups' })).toBeTruthy()
    expect(screen.getByText('Platform guild, CS leads')).toBeTruthy()
    const key = screen.getByRole('list', { name: 'Coloured groups' })
    expect(within(key).getByText('Platform guild')).toBeTruthy()
    expect(within(key).getByText('CS leads')).toBeTruthy()
    expect(within(key).queryByRole('switch')).toBeNull()
    expect(requested.some((url) => url.pathname === '/api/directory/people')).toBe(false)
  })

  it('colours the reader’s own groups when the address names none, and never guesses others', async () => {
    mount('/people?view=list&hl=groups')
    expect(await screen.findByText('Ana Group')).toBeTruthy()
    const key = screen.getByRole('list', { name: 'Coloured groups' })
    expect(within(key).getByText('Platform guild')).toBeTruthy()
    expect(requested.some((url) => url.pathname === '/api/directory/groups')).toBe(false)
  })

  it('says the reader is in no groups yet and colours nothing', async () => {
    me.body = { ...ME, groups: [] }
    mount('/people?view=list&hl=groups')
    expect(
      await screen.findByText(
        'You are in no groups yet. Add one in Display to colour its members.',
      ),
    ).toBeTruthy()
    expect(requested.some((url) => url.pathname.startsWith('/api/directory/groups'))).toBe(false)
  })

  it('says when the reader’s groups could not be loaded and loads them on Try again', async () => {
    me.fails = true
    mount('/people?view=chart&hl=groups')
    expect(await screen.findByText(/^Your groups could not be loaded\./)).toBeTruthy()
    expect(screen.queryByText(/You are in no groups yet/)).toBeNull()
    me.fails = false
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    const key = await screen.findByRole('list', { name: 'Coloured groups' })
    await waitFor(() => expect(within(key).getByText('Platform guild')).toBeTruthy())
  })

  it('lets the reader turn off a coloured group that is no longer shown', async () => {
    mount('/people?view=list&hl=groups&groups=g1%2Cg9')
    await userEvent.click(
      await screen.findByRole('button', { name: /^Display · Whole company · Groups/ }),
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Choose groups' }))
    const gone = await screen.findByRole('switch', { name: /^A group you can’t see/ })
    expect(gone).toBeChecked()
    await userEvent.click(gone)
    expect(await screen.findByText('Ana Group')).toBeTruthy()
    expect(screen.getByRole('switch', { name: /^A group you can’t see/ })).not.toBeChecked()
  })

  it('says when a group has more members than were loaded', async () => {
    mount('/people?view=list&hl=groups&groups=g3')
    expect(await screen.findByText('Cy Group')).toBeTruthy()
    expect(screen.getByText('1+')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: /^Display · Whole company · Groups/ }))
    await userEvent.click(await screen.findByRole('button', { name: 'Choose groups' }))
    expect(await screen.findByText(/first 1 of 3,214 members/)).toBeTruthy()
    const asked = requested.filter((url) => url.pathname === '/api/directory/groups/g3')
    expect(asked.map((url) => url.searchParams.get('limit'))).toEqual(['2000'])
  })

  it('shows the no-unit state for Groups on My unit when the reader has no unit', async () => {
    me.body = { ...ME, unit_path: null }
    mount('/people?view=list&who=mine&hl=groups&groups=g1')
    expect(await screen.findByText('No unit to show')).toBeTruthy()
    expect(screen.queryByText('Ana Group')).toBeNull()
    expect(screen.getByRole('button', { name: 'Show the whole company' })).toBeTruthy()
  })
})

describe('the search on the List', () => {
  it('takes focus on / unless another field is being typed in', async () => {
    mount('/people?view=list')
    const box = await screen.findByRole('combobox', { name: 'Find a person, unit or group' })
    expect(box.getAttribute('aria-keyshortcuts')).toBe('/')
    const other = document.createElement('input')
    document.body.append(other)
    other.focus()
    await userEvent.keyboard('/')
    expect(other).toHaveFocus()
    other.remove()
    await userEvent.keyboard('/')
    expect(box).toHaveFocus()
  })

  it('offers Clear search and filters when nobody matches, and clears both', async () => {
    mount('/people?view=list&q=zzz&hl=leads')
    expect(await screen.findByText('Nobody matches.')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Clear search and filters' }))
    expect(await screen.findByRole('button', { name: 'Display · Whole company' })).toBeTruthy()
    expect(screen.getByRole('combobox', { name: 'Find a person, unit or group' })).toHaveValue('')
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

  it('keeps only accounts outside the directory when a view is lit beside Groups', async () => {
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
      matched_views: ['leads'],
    })
    search.body = {
      ...SEARCH,
      data: [
        row('in@x.test', 'Inside Lead', true),
        row('out@x.test', 'Outside Lead', false),
        { ...row('ag1', 'Unplaced Agent', false), kind: 'agent', email: null },
      ],
      total: 3,
    }
    mount('/people?view=list&who=unit&unit=%21outside&hl=leads,agents,groups&groups=g1')
    expect(await screen.findByText('Outside Lead')).toBeTruthy()
    expect(screen.queryByText('Inside Lead')).toBeNull()
    expect(screen.queryByText('Unplaced Agent')).toBeNull()
  })
})
