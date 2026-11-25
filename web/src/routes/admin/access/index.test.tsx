import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { routeLinkClick } from '../../../clientLinks'
import { createAppRouter } from '../../../router'
import { stringifySearch } from '../../../searchParams'
import { SPLIT_QUERY } from '../../../patterns/useNarrow'

const group = (id: string, name: string, extra: Record<string, unknown> = {}) => ({
  id,
  name,
  display_name: name,
  is_everyone: false,
  is_system: false,
  is_google_managed: false,
  service_managed: false,
  member_count: 2,
  grant_count: 1,
  ...extra,
})

const OVERVIEW = {
  groups: [
    group('g-fin', 'Finance'),
    group('g-all', 'Everyone', { is_everyone: true, is_system: true, member_count: 5 }),
    group('g-adm', 'Admin', { is_system: true }),
  ],
  audiences: [],
  grants: [
    {
      id: 'gr-1',
      group_id: 'g-fin',
      resource_type: 'data_package',
      resource_id: 'sales',
      requirement: 'available',
      audience: 'g-fin',
      section: 'change_here',
    },
  ],
  resources: [
    {
      type_key: 'data_package',
      type_display: 'Data packages',
      family: 'knowledge',
      family_display: 'Knowledge',
      blocks: [{ id: 'b', name: 'All', items: [{ resource_id: 'sales', name: 'Sales core' }] }],
    },
  ],
  families: [{ key: 'knowledge', display_name: 'Knowledge' }],
  mcp_tool_grants: {},
  account_total: 5,
}

const MANAGED_GROUP = group('g-import', 'Imported finance', {
  service_managed: true,
  description: 'Imported for "Finance"',
})

const OWNED_GROUPS_ON = { plugins_destination: false, agents_inbox_next: false, owned_groups: true }

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const SUPER_ADMIN_OVERVIEW = {
  ...OVERVIEW,
  groups: [
    group('g-fin', 'Finance'),
    group('g-adm', 'Admin', {
      is_system: true,
      display_name: 'Content admin',
      super_admin_only: true,
    }),
    group('g-sa', 'Super Admin', { is_system: true, display_name: 'Super admin' }),
  ],
}

const SUPER_ADMINS = {
  mode: 'on',
  super_admins: [
    { user_id: 'u-root', email: 'root@example.com', name: 'Root', listed: true, active: true },
    {
      user_id: 'u-kim',
      email: 'kim@example.com',
      name: 'Kim',
      listed: false,
      active: true,
      source: 'super_admin',
    },
  ],
}

let overview: unknown = OVERVIEW
let groupList: unknown[] = []
let memberSearch: Promise<Response> | undefined
const calls: { url: string; body: unknown }[] = []

beforeEach(() => {
  overview = OVERVIEW
  groupList = []
  memberSearch = undefined
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const request =
      input instanceof Request
        ? input
        : new Request(new URL(String(input), 'http://localhost'), init)
    const url = new URL(request.url)
    if (request.method !== 'GET')
      calls.push({
        url: url.pathname,
        body: await request
          .clone()
          .json()
          .catch(() => null),
      })
    if (url.pathname === '/api/admin/groups' && request.method === 'GET') return json(groupList)
    if (url.pathname === '/api/directory/units')
      return json({
        units: [
          { name: 'Sales', unit_path: ['Sales'], member_count: 3, agent_count: 0, children: [] },
        ],
      })
    if (url.pathname === '/api/admin/unit-groups/preview')
      return json({
        unit_path: ['Sales'],
        include_below: true,
        people: 4,
        would_join: 3,
        without_account: 1,
        bare_unit_only: 2,
        sample: ['Ada Lovelace', 'Bo Berg', 'Cy Cole'],
      })
    if (url.pathname === '/api/admin/unit-groups' && request.method === 'POST')
      return json(
        {
          id: 'g-sales',
          name: 'Sales team',
          unit_path: ['Sales'],
          include_below: true,
          member_count: 3,
          joined: 3,
          without_account: 1,
        },
        201,
      )
    if (url.pathname === '/api/admin/access-overview') return json(overview)
    if (url.pathname === '/api/admin/super-admins') return json(SUPER_ADMINS)
    if (url.pathname === '/api/admin/groups/member-search')
      return memberSearch ?? json({ matches: [] })
    if (
      ['/api/admin/groups/g-adm/members', '/api/admin/groups/g-import/members'].includes(
        url.pathname,
      )
    )
      return json([])
    if (url.pathname === '/api/admin/groups/g-fin/members')
      return json([
        { user_id: 'u1', email: 'ada@example.com', name: 'Ada', active: true, source: 'admin' },
      ])
    if (url.pathname === '/api/users/summary')
      return json({ total: 5, allowed_domains: ['example.com'], google_synced_group_count: 0 })
    if (url.pathname === '/api/admin/agents') return json({ rows: [], pending_total: 0 })
    return json({}, 500)
  })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function mount(url = '/admin/access', switches: Bootstrap['switches'] = undefined) {
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: 'u-me', email: 'me@example.com', name: 'Me', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/admin/access',
    routes: [{ path: '/admin/access', spa: true }],
    switches,
  }
  const history = createMemoryHistory({ initialEntries: [url] })
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RouterProvider router={createAppRouter(bootstrap, api, history)} />
    </QueryClientProvider>,
  )
  return { bootstrap, history }
}

describe('/admin/access by group', () => {
  it('lists Everyone first and system groups last', async () => {
    mount()
    await screen.findByRole('heading', { name: 'Everyone' })
    const titles = screen.getAllByRole('link').map((a) => a.textContent ?? '')
    const order = ['Everyone', 'Finance', 'Admin'].map((n) =>
      titles.findIndex((t) => t.startsWith(n)),
    )
    expect(order).toEqual([...order].sort((a, b) => a - b))
  })

  it('opens a group beside the list with its members and what it can use', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await user.click(await screen.findByRole('link', { name: /^Finance/ }))
    await waitFor(() => expect(history.location.search).toContain('open=g-fin'))
    expect(await screen.findByText('ada@example.com')).toBeInTheDocument()
    expect(screen.getByText('Sales core')).toBeInTheDocument()
  })

  it('takes a legacy ?group= link to the same group', async () => {
    mount('/admin/access?group=g-fin')
    expect(await screen.findByRole('heading', { name: 'Finance' })).toBeInTheDocument()
  })

  it('keeps a grant bound to its group when member search finishes', async () => {
    const user = userEvent.setup()
    let finishSearch!: (response: Response) => void
    memberSearch = new Promise<Response>((resolve) => {
      finishSearch = resolve
    })
    const { history } = mount('/admin/access?q=Finance', OWNED_GROUPS_ON)
    await user.click(await screen.findByRole('button', { name: 'Grant access' }))
    expect(
      await screen.findByRole('dialog', { name: 'Grant access to Finance' }),
    ).toBeInTheDocument()

    finishSearch(json({ matches: [{ group_id: 'g-all' }], matched_people: 1 }))
    expect(await screen.findByText('Everyone', { exact: true })).toBeInTheDocument()
    expect(screen.getByRole('dialog', { name: 'Grant access to Finance' })).toBeInTheDocument()
    expect(history.location.search).toContain('open=g-fin')
  })

  it.each(['grant', 'edit'])(
    'does not open a %s dialog without an explicit group',
    async (dialog) => {
      mount(`/admin/access?dialog=${dialog}`)
      await screen.findByText('Finance', { exact: true })
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    },
  )

  it('keeps one full group list with the owned groups switch off', async () => {
    overview = { ...OVERVIEW, groups: [...OVERVIEW.groups, MANAGED_GROUP] }
    mount('/admin/access?view=service-managed')
    expect(await screen.findByRole('link', { name: /^Imported finance/ })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /^Finance/ })).toBeInTheDocument()
    expect(screen.queryByRole('radiogroup', { name: 'Group views' })).not.toBeInTheDocument()
  })

  it('keeps Delete bound to the search match when the owned groups switch is off', async () => {
    const user = userEvent.setup()
    const { history } = mount('/admin/access?q=Finance')
    await user.click(await screen.findByRole('button', { name: 'More actions for Finance' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Delete group' }))
    const dialog = await screen.findByRole('dialog', { name: 'Delete “Finance”?' })
    expect(new URLSearchParams(history.location.search).get('open')).toBe('g-fin')
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(dialog).not.toBeInTheDocument())
    expect(calls).toEqual([])
  })

  it('leaves the detail closed when no group matches with the owned groups switch off', async () => {
    const user = userEvent.setup()
    mount('/admin/access?q=Finance')
    expect(await screen.findByRole('heading', { name: 'Finance' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /^Finance/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Grant access' })).toBeInTheDocument()

    await user.type(screen.getByRole('searchbox', { name: 'Search groups' }), ' no-match')
    await waitFor(() => {
      expect(screen.queryByRole('link', { name: /^Finance/ })).not.toBeInTheDocument()
      expect(screen.queryByRole('heading', { name: 'Finance' })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Grant access' })).not.toBeInTheDocument()
    })
  })

  it('restores the managed view and a literal quoted search on mobile Back', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('matchMedia', (media: string) => ({
      matches: media === SPLIT_QUERY,
      media,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }))
    overview = { ...OVERVIEW, groups: [...OVERVIEW.groups, MANAGED_GROUP] }
    const q = '"Finance"'
    const { bootstrap, history } = mount(
      '/admin/access' + stringifySearch({ open: MANAGED_GROUP.id, q }),
      OWNED_GROUPS_ON,
    )
    const back = await screen.findByRole('link', { name: 'Access' })
    window.addEventListener('click', (event) => routeLinkClick(event, bootstrap, history), {
      once: true,
    })
    await user.click(back)
    expect(await screen.findByRole('searchbox', { name: 'Search groups' })).toHaveValue(q)
    expect(screen.getByRole('radio', { name: /Service-managed/ })).toBeChecked()
    expect(screen.getByRole('link', { name: /^Imported finance/ })).toBeInTheDocument()
  })

  it('offers app-building grants for matching groups in the active view', async () => {
    const user = userEvent.setup()
    overview = {
      ...OVERVIEW,
      groups: [...OVERVIEW.groups, MANAGED_GROUP],
      resources: [
        ...OVERVIEW.resources,
        {
          ...OVERVIEW.resources[0],
          type_key: 'data_app_authoring',
          type_display: 'Build apps',
          blocks: [],
        },
      ],
    }
    mount('/admin/access?capability=data_app_authoring&q=Imported', OWNED_GROUPS_ON)
    const managedView = await screen.findByRole('radio', { name: /Service-managed/ })
    expect(
      screen.queryByRole('button', { name: 'Let Imported finance build apps' }),
    ).not.toBeInTheDocument()
    await user.click(managedView)
    expect(
      await screen.findByRole('button', { name: 'Let Imported finance build apps' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('searchbox', { name: 'Search groups' })).toHaveValue('Imported')
  })

  it('shows Admin as Content admin and leaves its members to a super admin', async () => {
    overview = SUPER_ADMIN_OVERVIEW
    mount('/admin/access?open=g-adm')
    expect(await screen.findByRole('heading', { name: 'Content admin' })).toBeInTheDocument()
    expect(
      await screen.findByText(/Only a super admin changes who is in Content admin/),
    ).toBeInTheDocument()
    expect(screen.queryByRole('combobox', { name: /Add someone to/ })).not.toBeInTheDocument()
  })

  it('lists the super admins and says which ones instance.yaml names', async () => {
    overview = SUPER_ADMIN_OVERVIEW
    mount('/admin/access?open=g-sa')
    expect(await screen.findByRole('heading', { name: 'Super admin' })).toBeInTheDocument()
    expect(await screen.findByText('root@example.com')).toBeInTheDocument()
    expect(screen.getByText('Listed in instance.yaml')).toBeInTheDocument()
    expect(screen.getByText('Added by a super admin')).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Make someone a super admin' })).toBeInTheDocument()
  })

  it('shows read-only unit group members and keeps Change unit bound to that group', async () => {
    const user = userEvent.setup()
    groupList = [
      {
        ...group('g-fin', 'Finance'),
        origin: 'directory',
        unit_path: ['Sales'],
        include_below: true,
      },
    ]
    const { history } = mount('/admin/access?q=Finance')
    expect(await screen.findByText('ada@example.com')).toBeInTheDocument()
    expect(
      screen.getByText(/Members follow the directory: Sales and everything below it/),
    ).toBeInTheDocument()
    expect(screen.queryByPlaceholderText('Add people by name or email')).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Change unit' }))
    const dialog = await screen.findByRole('dialog', { name: 'Change unit' })
    expect(within(dialog).getByText(/^Members of Finance follow the directory/)).toBeInTheDocument()
    expect(new URLSearchParams(history.location.search).get('open')).toBe('g-fin')
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(dialog).not.toBeInTheDocument())
    expect(screen.getByRole('heading', { name: 'Finance' })).toBeInTheDocument()
  })

  it('creates a group from a unit after showing who would join', async () => {
    const user = userEvent.setup()
    mount('/admin/access?dialog=new', {
      plugins_destination: false,
      agents_inbox_next: false,
      unit_groups: true,
    })
    await user.click(await screen.findByRole('radio', { name: /From a unit/ }))
    await user.type(screen.getByLabelText('Name'), 'Sales team')
    await user.click(await screen.findByRole('combobox', { name: 'Unit' }))
    await user.click(await screen.findByRole('option', { name: 'Sales' }))
    expect(
      await screen.findByText(/3 accounts would join now: Ada Lovelace, Bo Berg, Cy Cole/),
    ).toBeInTheDocument()
    expect(
      screen.getByText(/1 person in that part of the tree has no account yet/),
    ).toBeInTheDocument()
    expect(
      screen.getByText(/2 people in the directory name only "Sales" without its path/),
    ).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Create group' }))
    await waitFor(() =>
      expect(calls.find((c) => c.url === '/api/admin/unit-groups')?.body).toEqual({
        name: 'Sales team',
        description: null,
        unit_path: ['Sales'],
        include_below: true,
      }),
    )
  })
})
