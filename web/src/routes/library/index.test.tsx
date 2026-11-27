import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { page, SECTION } from '../../features/library/fixtures'
import type { RowPage } from '../../features/library/types'
import { createAppRouter } from '../../router'

const calls: { method: string; path: string }[] = []
const searches: URLSearchParams[] = []
let pageStatus = 200
let sections: (() => unknown[]) | null = null
let membershipStatus = 200
let inStack = false

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const access = (member: boolean) => ({
  member,
  actions: {
    add: { available: !member, reason: null, label: 'Add to my agents' },
    remove: { available: member, reason: null, label: 'Remove' },
  },
})

const row = (id: string, name: string, kind: string, overrides: Partial<RowPage> = {}) => ({
  key: `${kind}:${id}`,
  kind,
  id,
  backing: {},
  name,
  description: '',
  owner: {},
  sharing: {},
  access: access(overrides.stack_state === 'in_stack'),
  detail_path: `/library/${id}`,
  connection: null,
  page: page(overrides),
})

const section = (key: string, tab: string, label: string, kind: string, rows: unknown[]) => ({
  ...SECTION,
  key,
  tab,
  label,
  kind,
  count: rows.length,
  rows,
})

const folder = row('col1', 'Customer interviews', 'files', {
  is_folder: true,
  slug: 'customer-interviews',
  file_count: 1,
  file_id: '',
  stack_state: '',
})
const looseFile = row('doc1', 'Org chart', 'files')
const plugin = () =>
  row('p1', 'Weekly digest', 'plugin', {
    type_key: 'plugin',
    tab: 'capabilities',
    stack_state: inStack ? 'in_stack' : 'available',
    file_id: '',
    share_type: null,
  })

const skill = () =>
  row('s1', 'Churn analysis', 'skill', {
    type_key: 'skill',
    tab: 'capabilities',
    file_id: '',
    ownership: 'shared_with_me',
  })
const linear = {
  ...row('lin', 'Linear', 'mcp_source', {
    type_key: 'mcp_source',
    tab: 'capabilities',
    file_id: '',
    stack_state: 'in_stack',
    stack_locked: true,
  }),
  connection: { scope: 'per_user', state: 'sign_in_needed' },
}
const memory = () =>
  section('memory_domain', 'knowledge', 'Memory', 'memory', [
    row('m1', 'Finance policies', 'memory_domain', { stack_state: 'in_stack' }),
  ])

const fullSections = () => [
  section('files', 'knowledge', 'Files', 'library', [folder, looseFile]),
  section('plugin', 'capabilities', 'Plugins', 'plugin', [plugin()]),
]

const response = () => ({
  tabs: [],
  counts: { in_stack: inStack ? 1 : 0 },
  sections: (sections ?? fullSections)(),
  definitions: null,
  load_errors: [],
  grantable_exists: false,
  connected: true,
  show_unverified_trust: false,
  entity_facets: [],
  add_menu: {
    source: false,
    tools: false,
    package: false,
    apps: false,
    build: false,
    upload: true,
    agent: false,
  },
  narrowed: false,
  lede: 'Everything your agents can draw on.',
  folder_peek: 10,
  is_admin: false,
  user_id: '1',
})

beforeEach(() => {
  calls.length = 0
  searches.length = 0
  pageStatus = 200
  membershipStatus = 200
  inStack = false
  sections = null
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(typeof input === 'string' ? new URL(input, location.href) : input, init)
    const url = new URL(req.url)
    calls.push({ method: req.method, path: url.pathname })
    if (url.pathname === '/api/library/page')
      return pageStatus === 200 ? json(response()) : json({ detail: 'boom' }, pageStatus)
    if (url.pathname === '/api/library/folders/col1/files')
      return json({
        collection_id: 'col1',
        slug: 'customer-interviews',
        files: [{ id: 'f1', name: 'Interview notes', detail_path: '/library/f1', page: page() }],
        total: 1,
        hidden: 0,
      })
    if (url.pathname === '/api/collections/search') searches.push(url.searchParams)
    if (
      url.pathname === '/api/collections/search' &&
      url.searchParams.get('q') === 'orchid nothing'
    )
      return json({
        results: [],
        searched_in: { count: 1, names: ['Garden'], path_prefix: null },
      })
    if (url.pathname === '/api/collections/search' && url.searchParams.get('q') === 'orchid shelf')
      return json({
        results: [
          {
            file_id: 'cf7',
            filename: 'nursery.md',
            text: 'Water the orchid weekly.',
            matched_on: 'body',
          },
          {
            file_id: 'cf6',
            filename: 'greenhouse.md',
            text: 'The orchid shelf needs shade.',
            matched_on: 'body',
          },
        ],
        searched_in: { count: 1, names: ['Garden'], path_prefix: null },
      })
    if (url.pathname === '/api/collections/search' && url.searchParams.get('q') === 'orchid')
      return json({
        results: [
          { file_id: 'cf9', filename: 'orchid.pdf', matched_on: 'filename' },
          {
            file_id: 'cf8',
            filename: 'greenhouse.md',
            path: 'Garden/greenhouse.md',
            text: 'The orchid shelf needs shade.',
            matched_on: 'body',
          },
        ],
        searched_in: { count: 2, names: ['Policies', 'Sales'], path_prefix: null },
      })
    if (url.pathname === '/api/collections/col9/files/cf1/preview')
      return json({
        kind: 'text',
        text: '# Travel\nThe finance policy covers travel and expenses.',
        reason: null,
        offset: 0,
        truncated: false,
        ...(url.searchParams.get('find') === 'The finance policy covers travel and expenses.'
          ? { match: { start: 9, end: 55 } }
          : {}),
      })
    if (url.pathname === '/api/collections/search')
      return json({
        results: [
          {
            file_id: 'cf1',
            corpus_id: 'col9',
            filename: 'Finance_policy_v2.docx',
            path: 'Policies/Finance/Finance_policy_v2.docx',
            source_url: 'https://example.com/finance-policy',
            text: 'The finance policy covers travel and expenses.',
            matched_on: 'body',
          },
        ],
        searched_in: { count: 2, names: ['Policies', 'Sales'], path_prefix: null },
      })
    if (url.pathname === '/api/marketplace/curated/team/weekly-digest')
      return json({
        skills: [
          { name: 'pipeline-digest', description: 'Summarises the week in pipeline. Long tail.' },
          { name: 'renewal-watch', description: 'Flags renewals at risk.' },
        ],
        agents: [],
        commands: [{ name: 'digest' }],
        hooks: [],
        mcps: [],
      })
    if (url.pathname === '/api/library/plugin/p1/membership') {
      if (membershipStatus !== 200) return json({ detail: 'nope' }, membershipStatus)
      inStack = req.method === 'POST'
      return json({})
    }
    return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

function mount(path = '/library', pluginsDestination = true) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'person@example.com', name: 'Pat', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: new URL(path, 'http://localhost').pathname,
    routes: [
      { path: '/library', spa: true },
      { path: '/plugins', spa: true },
    ],
    switches: { plugins_destination: pluginsDestination },
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

describe('Library page', () => {
  it('keeps the classic Library while the Plugins destination is off', async () => {
    mount('/library?view=plugins', false)
    await screen.findByText('Weekly digest')
    const tabs = within(screen.getByRole('navigation', { name: 'Views' }))
    expect(tabs.getByRole('link', { current: 'page' })).toHaveTextContent(/^Skills/)
    expect(tabs.getByRole('link', { name: /^Overview/ })).toBeInTheDocument()
  })

  it('invites an empty library to upload', async () => {
    sections = () => []
    mount()
    expect(await screen.findAllByRole('button', { name: 'Upload files' })).toHaveLength(2)
    expect(screen.queryByText('Customer interviews')).not.toBeInTheDocument()
  })

  it('opens the upload dialog from an upload link, and drops the link once it closes', async () => {
    const router = mount('/library?upload=1')
    expect(await screen.findByRole('dialog', { name: 'Upload files' })).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(router.state.location.search).not.toHaveProperty('upload'))
    expect(screen.queryByRole('dialog', { name: 'Upload files' })).not.toBeInTheDocument()
  })

  it('offers a retry when the page cannot load', async () => {
    pageStatus = 500
    mount()
    const retry = await screen.findByRole('button', { name: 'Try again' })
    pageStatus = 200
    await userEvent.click(retry)
    expect(await screen.findByText('Org chart')).toBeInTheDocument()
  })

  it('clears a search that matches nothing', async () => {
    mount('/library?q=zzzz&view=files')
    const clear = await screen.findAllByRole('button', { name: 'Clear search' })
    expect(screen.queryByText('Customer interviews')).not.toBeInTheDocument()
    await userEvent.click(clear[0]!)
    expect(await screen.findByText('Customer interviews')).toBeInTheDocument()
  })

  it('adds a plugin and removes it again, and the row stays where it is', async () => {
    mount('/plugins?view=plugins')
    const add = () => screen.findByRole('button', { name: 'Add Weekly digest to your agents' })
    membershipStatus = 500
    await userEvent.click(await add())
    await waitFor(() => expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1))
    expect(await add()).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'Remove Weekly digest from your agents' }),
    ).not.toBeInTheDocument()
    membershipStatus = 200
    await userEvent.click(await add())
    await userEvent.click(
      await screen.findByRole('button', { name: 'Remove Weekly digest from your agents' }),
    )
    expect(await add()).toBeInTheDocument()
    expect(screen.getByText('Weekly digest')).toBeInTheDocument()
  })

  it('loads a folder files when it is opened', async () => {
    mount('/library?view=files')
    await userEvent.click(
      await screen.findByRole('button', { name: 'Show files in Customer interviews' }),
    )
    expect(await screen.findByText('Interview notes')).toBeInTheDocument()
  })

  it('opens and closes the details panel', async () => {
    mount('/library?view=files')
    const name = await screen.findByText('Org chart')
    await userEvent.click(name.closest('tr') as HTMLElement)
    const panel = await screen.findByRole('dialog', { name: /Org chart/ })
    expect(within(panel).getByText('Org chart')).toBeInTheDocument()
    expect(within(panel).getByRole('link', { name: 'Open' })).toHaveAttribute(
      'href',
      '/library/doc1',
    )
    await userEvent.keyboard('{Escape}')
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: /Org chart/ })).not.toBeInTheDocument(),
    )
  })

  it('groups data by kind, and regroups it by owner with a Kind column', async () => {
    sections = () => [
      section('data_package', 'knowledge', 'Data packages', 'data', [
        row('d1', 'Revenue', 'data_package', { file_id: '' }),
      ]),
      section('recipe', 'knowledge', 'Recipes', 'recipe', [
        row('r1', 'Churn by tier', 'recipe', { file_id: '' }),
      ]),
    ]
    mount('/library?view=data&group=kind')
    expect(await screen.findByRole('button', { name: /^Data packages/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Recipes/ })).toBeInTheDocument()
    expect(screen.getAllByRole('table')).toHaveLength(1)
    expect(screen.queryByRole('columnheader', { name: 'Kind' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Display/ }))
    await userEvent.click(await screen.findByRole('combobox', { name: /Group/ }))
    await userEvent.click(await screen.findByRole('option', { name: 'Owner' }))
    expect(await screen.findByRole('columnheader', { name: 'Kind' })).toBeInTheDocument()
  })

  it('does not offer custom views', async () => {
    sections = () => [...fullSections(), memory()]
    mount('/library?view=files&group=owner')
    await screen.findByRole('navigation', { name: 'Views' })
    expect(screen.queryByRole('button', { name: 'New view' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save as view' })).not.toBeInTheDocument()
  })

  it('lists every kind on All, slices by kind, and the title stays Library', async () => {
    sections = () => [...fullSections(), memory()]
    mount('/library')
    expect(await screen.findByText('Finance policies')).toBeInTheDocument()
    expect(screen.getByText('Org chart')).toBeInTheDocument()
    expect(screen.getByText('Data, files and memory your agents can use.')).toBeInTheDocument()
    const all = within(screen.getByRole('navigation', { name: 'Views' }))
    expect(all.getByRole('link', { current: 'page' })).toHaveTextContent(/^All/)
    await userEvent.click(all.getByRole('link', { name: /^Memory/ }))
    await waitFor(() => expect(screen.queryByText('Org chart')).not.toBeInTheDocument())
    const tabs = within(screen.getByRole('navigation', { name: 'Views' }))
    expect(tabs.getByRole('link', { name: /^All/ })).toBeInTheDocument()
    expect(tabs.getByRole('link', { name: /^Files/ })).toBeInTheDocument()
    expect(tabs.getByRole('link', { name: /^Memory/ })).toBeInTheDocument()
    expect(tabs.queryByRole('link', { name: /^Overview/ })).not.toBeInTheDocument()
    expect(tabs.queryByRole('link', { name: /^Skills/ })).not.toBeInTheDocument()
    expect(tabs.getByRole('link', { current: 'page' })).toHaveTextContent(/^Memory/)
    expect(screen.queryByText('Weekly digest')).not.toBeInTheDocument()
    const title = screen.getByRole('heading', { level: 1 }).textContent
    await userEvent.setup().click(tabs.getByRole('link', { name: /^Files/ }))
    await waitFor(() =>
      expect(tabs.getByRole('link', { current: 'page' })).toHaveTextContent(/^Files/),
    )
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe(title)
  })

  it('opens an old section link on All, next to every other kind', async () => {
    sections = () => [...fullSections(), memory()]
    mount('/library?section=files')
    expect(await screen.findByText('Org chart')).toBeInTheDocument()
    expect(screen.getByText('Finance policies')).toBeInTheDocument()
    expect(
      within(screen.getByRole('navigation', { name: 'Views' })).getByRole('link', {
        current: 'page',
      }),
    ).toHaveTextContent(/^All/)
  })

  it('hides the kind slice when you hold only one kind', async () => {
    mount('/library')
    expect(await screen.findByText('Org chart')).toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Views' })).not.toBeInTheDocument()
  })

  it('opens an old link on the first tab that holds something', async () => {
    mount('/library?tab=capabilities')
    expect(await screen.findByRole('heading', { level: 1, name: /^Library/ })).toBeInTheDocument()
    expect(await screen.findByText('Org chart')).toBeInTheDocument()
  })

  it('searches every kind on All, and points a sliced search with no matches back to All', async () => {
    sections = () => [...fullSections(), memory()]
    mount('/library?view=files&q=finance')
    await userEvent.click(await screen.findByRole('button', { name: 'Show 1 in All' }))
    expect(await screen.findByText('Finance policies')).toBeInTheDocument()
    expect(
      within(screen.getByRole('navigation', { name: 'Views' })).getByRole('link', {
        current: 'page',
      }),
    ).toHaveTextContent(/^All/)
  })

  it('finds words inside files across the Library, with the folder and a source link', async () => {
    mount('/library?q=finance')
    expect(await screen.findByText('Policies › Finance', {}, { timeout: 5000 })).toBeInTheDocument()
    const found = screen.getByRole('region', { name: 'Found inside files' })
    expect(within(found).getByText(/Searched Policies, Sales/)).toBeInTheDocument()
    expect(within(found).getByRole('link', { name: /Finance_policy_v2/ })).toHaveAttribute(
      'href',
      'https://example.com/finance-policy',
    )
  })

  it('previews an inside-files result over the page, with the passage marked', async () => {
    mount('/library?q=finance')
    expect(await screen.findByText('Policies › Finance', {}, { timeout: 5000 })).toBeInTheDocument()
    const found = screen.getByRole('region', { name: 'Found inside files' })
    const preview = within(found).getByRole('button', { name: /Preview/ })
    await userEvent.click(preview)
    const sheet = await screen.findByRole('dialog', { name: /Finance_policy_v2/ })
    const mark = await within(sheet).findByText('The finance policy covers travel and expenses.', {
      selector: 'mark',
    })
    expect(mark).toBeInTheDocument()
    expect(within(sheet).getByRole('button', { name: /Ask about this file/ })).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() => expect(preview).toHaveFocus())
    const row = within(found).getByText(
      (_, element) =>
        element?.classList.contains('chat-things__snippet') === true &&
        element.textContent === 'The finance policy covers travel and expenses.',
    )
    await userEvent.click(row)
    await screen.findByRole('dialog', { name: /Finance_policy_v2/ })
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() => expect(row.closest('li')).toHaveFocus())
  })

  it('tucks files that hold only some of the searched words under their own link', async () => {
    mount('/library?q=orchid%20shelf')
    const found = () => screen.getByRole('region', { name: 'Found inside files' })
    await waitFor(() => expect(within(found()).getByText(/greenhouse\.md/)).toBeInTheDocument(), {
      timeout: 5000,
    })
    expect(within(found()).getByText('Found 1 file')).toBeInTheDocument()
    expect(within(found()).queryByText(/nursery\.md/)).not.toBeInTheDocument()
    await userEvent.click(within(found()).getByRole('button', { name: 'Show 1 weaker match' }))
    expect(within(found()).getByText(/nursery\.md/)).toBeInTheDocument()
    expect(within(found()).getByText(/Has only some of your words/)).toBeInTheDocument()
    expect(within(found()).getByRole('button', { name: 'Hide weaker match' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })

  it('narrows the inside-files search to the chosen file formats', async () => {
    mount('/library?q=finance&fmt=PDF,DOCX')
    expect(await screen.findByText('Policies › Finance', {}, { timeout: 5000 })).toBeInTheDocument()
    const sent = searches.at(-1)
    expect(sent?.getAll('format').sort()).toEqual(['docx', 'pdf'])
  })

  it('names the chosen formats when no file of them mentions the words', async () => {
    mount('/library?q=orchid%20nothing&fmt=PDF,DOCX')
    expect(
      await screen.findByText(
        'No PDF or DOCX file you can open mentions “orchid nothing” inside.',
        {},
        { timeout: 5000 },
      ),
    ).toBeInTheDocument()
  })

  it('keeps files that matched only by name out of the inside-files results', async () => {
    mount('/library?q=orchid')
    const found = () => screen.getByRole('region', { name: 'Found inside files' })
    await waitFor(() => expect(within(found()).getByText(/greenhouse\.md/)).toBeInTheDocument(), {
      timeout: 5000,
    })
    expect(within(found()).queryByText(/orchid\.pdf/)).not.toBeInTheDocument()
  })

  it('arrives on a section and highlights a new row', async () => {
    const scroll = vi.spyOn(Element.prototype, 'scrollIntoView')
    mount('/plugins?view=plugins&new=p1')
    await screen.findByText('Weekly digest')
    await waitFor(() =>
      expect(
        scroll.mock.contexts.some((el) => (el as Element).textContent?.includes('Weekly digest')),
      ).toBe(true),
    )
  })
})

describe('Ask or search box', () => {
  it.each([
    {
      surface: 'Library',
      path: '/library',
      seed: () => [
        section('files', 'knowledge', 'Files', 'library', [
          folder,
          row('doc2', 'Board notes', 'files', {
            owner_label: 'dana.kral@example.com',
            ownership: 'shared_with_me',
          }),
        ]),
        memory(),
      ],
      ready: 'Board notes',
      placeholder: 'Ask or search, e.g. files Dana added this week',
      typed: 'files from dana',
      expected: { view: 'files', owner: 'dana.kral@example.com' },
      hidden: 'Finance policies',
    },
    {
      surface: 'Plugins',
      path: '/plugins',
      seed: () => [
        ...fullSections(),
        section('skill', 'capabilities', 'Skills', 'skill', [
          skill(),
          row('s2', 'Renewal prep', 'skill', { type_key: 'skill', file_id: '', ownership: 'mine' }),
        ]),
      ],
      ready: 'Churn analysis',
      placeholder: 'Ask or search, e.g. skills I made',
      typed: 'skills I made',
      expected: { view: 'skills', owner: 'You' },
      hidden: 'Weekly digest',
    },
  ])(
    '$surface turns a typed sentence into a slice and an owner filter on Enter',
    async ({ path, seed, ready, placeholder, typed, expected, hidden }) => {
      sections = seed
      const router = mount(path)
      await screen.findByText(ready)
      await userEvent.type(screen.getByPlaceholderText(placeholder), `${typed}{Enter}`)
      await waitFor(() => expect(router.state.location.search).toMatchObject(expected))
      expect(router.state.location.search).not.toHaveProperty('q')
      expect(screen.queryByText(hidden)).not.toBeInTheDocument()
    },
  )
})

describe('Plugins page', () => {
  it('opens on All with every kind grouped, and the slice narrows to one kind', async () => {
    sections = () => [
      ...fullSections(),
      section('skill', 'capabilities', 'Skills', 'skill', [skill()]),
    ]
    mount('/plugins')
    expect(await screen.findByRole('heading', { level: 1, name: /^Plugins/ })).toBeInTheDocument()
    expect(await screen.findByText('Churn analysis')).toBeInTheDocument()
    expect(screen.getByText('Weekly digest')).toBeInTheDocument()
    expect(screen.queryByText('Org chart')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Skills/ })).toBeInTheDocument()
    const tabs = within(screen.getByRole('navigation', { name: 'Views' }))
    expect(tabs.getByRole('link', { current: 'page' })).toHaveTextContent(/^All/)
    expect(tabs.queryByRole('link', { name: /^Connections/ })).not.toBeInTheDocument()
    await userEvent.click(tabs.getByRole('link', { name: /^Skills/ }))
    await waitFor(() => expect(screen.queryByText('Weekly digest')).not.toBeInTheDocument())
    expect(screen.getByText('Churn analysis')).toBeInTheDocument()
  })

  it('shows what a plugin includes when you open it', async () => {
    sections = () => [
      section('plugin', 'capabilities', 'Plugins', 'plugin', [
        { ...plugin(), detail_path: '/marketplace/curated/team/weekly-digest' },
      ]),
    ]
    mount('/plugins?view=plugins&sel=plugin%3Ap1')
    const panel = await screen.findByRole('dialog', { name: /Weekly digest/ })
    expect(await within(panel).findByText('Includes 2 skills')).toBeInTheDocument()
    expect(within(panel).getByText('Pipeline digest')).toBeInTheDocument()
    expect(within(panel).getByText('Summarises the week in pipeline.')).toBeInTheDocument()
    expect(within(panel).getByText('Also 1 command.')).toBeInTheDocument()
  })

  it('lists connections that need your sign-in at the top of All, and opens one', async () => {
    sections = () => [
      ...fullSections(),
      section('mcp_source', 'capabilities', 'Connections', 'connection', [linear]),
    ]
    mount('/plugins')
    await screen.findByRole('heading', { level: 1, name: /^Plugins/ })
    expect(screen.queryByText(/need you to sign in|needs you to sign in/)).not.toBeInTheDocument()
    const heads = await screen.findAllByRole('heading', { level: 2 })
    expect(heads[0]).toHaveTextContent(/^Needs your sign-in/)
    await userEvent.click(screen.getByRole('button', { name: 'Sign in to Linear' }))
    expect(await screen.findByRole('dialog', { name: /Linear/ })).toBeInTheDocument()
  })
})
