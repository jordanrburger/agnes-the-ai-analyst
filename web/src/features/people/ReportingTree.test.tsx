import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { Profiler } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { sessionFetch } from '../../api/sessionExpiry'
import { IDENTITY_COLORS } from '../../patterns/identityColors'
import { ReportingTree } from './ReportingTree'
import type { GroupsLayer, LayerGroup } from './useGroupsLayer'

function node(id: string, parent: string | null, count: number) {
  return {
    id,
    kind: 'person',
    name: id.replace('person:', ''),
    email: `${id.replace('person:', '')}@x.test`,
    user_id: null,
    title: null,
    unit: null,
    unit_path: null,
    parent_id: parent,
    root_reason: parent ? null : 'no_manager',
    level: 0,
    children_count: count,
    descendants_count: count,
    children_included: true,
    agent: null,
    status: 'active',
    highlight_match: id === 'person:ana',
    highlight_below: id === 'person:ceo' ? 1 : 0,
  }
}

const NODES = [
  node('person:ceo', null, 3),
  node('person:ana', 'person:ceo', 1),
  node('person:ben', 'person:ceo', 0),
  node('person:cleo', 'person:ceo', 0),
  node('person:dan', 'person:ana', 0),
]

const failing = { reveal: false, total: 1 }

vi.mock('../../api/sessionExpiry', () => ({
  sessionFetch: vi.fn(async (path: string) => {
    if (path.includes('highlight=my_unit'))
      return new Response(
        JSON.stringify({
          detail: { error: 'reporting_lines_view_unavailable', message: 'You are not placed.' },
        }),
        { status: 409, headers: { 'Content-Type': 'application/json' } },
      )
    if (path.includes('access_group=gone'))
      return new Response(
        JSON.stringify({ detail: { error: 'people_group_not_found', message: 'No such group.' } }),
        { status: 404, headers: { 'Content-Type': 'application/json' } },
      )
    if (failing.reveal && path.includes('reveal_offset='))
      return new Response(JSON.stringify({ detail: 'down' }), { status: 500 })
    if (path.startsWith('/api/directory/person'))
      return new Response(
        JSON.stringify({
          email: 'ceo@x.test',
          name: 'Ceo',
          manager: { email: 'board@x.test', name: 'Board Chair', title: 'Chair' },
          reports: [],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )
    const body = path.startsWith('/api/directory/reporting-lines')
      ? {
          nodes: NODES,
          root_ids: ['person:ceo'],
          roots_total: 1,
          focus_id: null,
          total: NODES.length,
          outside_directory_count: 0,
          directory_empty: false,
          viewer_outside_directory: false,
          highlight_total: path.includes('access_group=g1') ? 2 : failing.total,
          highlight_revealed: path.includes('reveal=true') ? Math.min(failing.total, 200) : 0,
        }
      : { data: [], next_cursor: null }
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }),
}))

afterEach(() => vi.restoreAllMocks())

describe('Reporting lines after Expand all', () => {
  it('settles instead of re-rendering in a loop', async () => {
    const errors = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    let commits = 0
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <Profiler id="tree" onRender={() => (commits += 1)}>
          <ReportingTree
            show="people"
            levels={3}
            from={undefined}
            focus={undefined}
            viewer="ana@x.test"
            isAdmin={false}
            onLevels={() => undefined}
            onFrom={() => undefined}
            onFocus={() => undefined}
          />
        </Profiler>
      </QueryClientProvider>,
    )
    await screen.findByRole('tree', { name: 'Org chart' })
    fireEvent.click(screen.getByRole('button', { name: 'Expand all' }))
    await new Promise((done) => setTimeout(done, 100))
    const settled = commits
    await new Promise((done) => setTimeout(done, 300))
    expect(commits - settled).toBeLessThan(5)
    expect(screen.getByRole('tree', { name: 'Org chart' })).toBeTruthy()
    const depth = errors.mock.calls.filter((call) =>
      String(call[0]).includes('Maximum update depth'),
    )
    expect(depth).toEqual([])
  })
})

describe('Reporting lines with a view', () => {
  it('asks for the view, sums it up, opens the paths and shows no focus view or start chip', async () => {
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <ReportingTree
          show="agents"
          group="leads"
          levels={3}
          from={undefined}
          focus={undefined}
          viewer="ana@x.test"
          isAdmin={false}
          onLevels={() => undefined}
          onFrom={() => undefined}
          onFocus={() => undefined}
        />
      </QueryClientProvider>,
    )
    await screen.findByRole('tree', { name: 'Org chart' })
    const paths = () => vi.mocked(sessionFetch).mock.calls.map((call) => String(call[0]))
    const asked = paths().filter((path) => path.includes('highlight=leads'))
    expect(asked.length).toBeGreaterThan(0)
    expect(asked.every((path) => path.includes('reveal=true') && !path.includes('focus='))).toBe(
      true,
    )
    expect(screen.getByText(/1 lead in the company/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Show where' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Show focus view' })).toBeNull()
    expect(screen.queryByText(/^From:/)).toBeNull()
    const folded = screen.getByText(/more here/).closest('[data-more]')
    expect(folded).toBeTruthy()
    expect(screen.queryByRole('treeitem', { name: /^ben/ })).toBeNull()
    expect(screen.getByRole('treeitem', { name: /^ana/ })).toBeTruthy()
  })
})

function mountView(group: 'my_unit' | 'leads', onClearWho = vi.fn()) {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <ReportingTree
        show="agents"
        group={group}
        levels={3}
        from={undefined}
        focus={undefined}
        viewer="ana@x.test"
        isAdmin={false}
        onClearWho={onClearWho}
        onLevels={() => undefined}
        onFrom={() => undefined}
        onFocus={() => undefined}
      />
    </QueryClientProvider>,
  )
  return onClearWho
}

describe('Reporting lines with a view from one person down', () => {
  it('names the person the chart starts from instead of the company', async () => {
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <ReportingTree
          show="people"
          group="leads"
          levels={3}
          from="ceo@x.test"
          focus={undefined}
          viewer="ana@x.test"
          isAdmin={false}
          onLevels={() => undefined}
          onFrom={() => undefined}
          onFocus={() => undefined}
        />
      </QueryClientProvider>,
    )
    expect(await screen.findByText(/1 lead from ceo down/)).toBeTruthy()
    expect(screen.queryByText(/in the company/)).toBeNull()
  })

  it('offers the way up to the manager of the person it starts from', async () => {
    const from = vi.fn()
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <ReportingTree
          show="people"
          levels={3}
          from="ceo@x.test"
          focus={undefined}
          viewer="ana@x.test"
          isAdmin={false}
          onLevels={() => undefined}
          onFrom={from}
          onFocus={() => undefined}
        />
      </QueryClientProvider>,
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Up to Board Chair' }))
    expect(from).toHaveBeenCalledWith('board@x.test')
  })
})

describe('Reporting lines when a view cannot run', () => {
  it('says the viewer has no unit and offers the whole company instead of a dead Try again', async () => {
    const clear = mountView('my_unit')
    expect(
      await screen.findByText(/not in the directory yet, so there is no unit of yours/),
    ).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Show the whole company' }))
    expect(clear).toHaveBeenCalled()
  })

  it('says when the next paths failed to open and tries again', async () => {
    failing.reveal = true
    failing.total = 201
    mountView('leads')
    await screen.findByRole('tree', { name: 'Org chart' })
    expect(screen.getByText(/the first 200 shown/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Show the next 1' }))
    expect(await screen.findByText(/The paths could not be opened/)).toBeTruthy()
    failing.reveal = false
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await new Promise((done) => setTimeout(done, 50))
    expect(screen.queryByText(/The paths could not be opened/)).toBeNull()
    failing.total = 1
  })
})

function mountGroup(accessGroup: string | string[], onClearGroup = vi.fn()) {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <ReportingTree
        show="people"
        group="access_group"
        accessGroups={[accessGroup].flat()}
        onClearGroup={onClearGroup}
        levels={3}
        from={undefined}
        focus={undefined}
        viewer="ana@x.test"
        isAdmin={false}
        onLevels={() => undefined}
        onFrom={() => undefined}
        onFocus={() => undefined}
      />
    </QueryClientProvider>,
  )
}

describe('the Groups highlight with one group', () => {
  it('asks for the group, counts its members and says nothing else is lit', async () => {
    vi.mocked(sessionFetch).mockClear()
    mountGroup('g1')
    await screen.findByRole('tree', { name: 'Org chart' })
    const paths = vi.mocked(sessionFetch).mock.calls.map((call) => String(call[0]))
    expect(paths.some((path) => path.includes('highlight=access_group&access_group=g1'))).toBe(true)
    expect(screen.getByText(/2 members in the company/)).toBeTruthy()
  })

  it('asks for several groups by repeating the parameter', async () => {
    vi.mocked(sessionFetch).mockClear()
    mountGroup(['g1', 'g2'])
    await screen.findByRole('tree', { name: 'Org chart' })
    const paths = vi.mocked(sessionFetch).mock.calls.map((call) => String(call[0]))
    expect(paths.some((path) => path.includes('access_group=g1&access_group=g2'))).toBe(true)
  })

  it('says a group that is not shown is gone and offers to clear it', async () => {
    const clear = vi.fn()
    mountGroup('gone', clear)
    expect(
      await screen.findByText('That group is not shown in People any more. Choose another group.'),
    ).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Clear the group' }))
    expect(clear).toHaveBeenCalled()
  })
})

function layerGroup(id: string, label: string, slot: number, members: string[]): LayerGroup {
  return {
    id,
    label,
    origin: undefined,
    memberCount: members.length,
    listed: members.length,
    loadedCount: members.length,
    truncated: false,
    on: true,
    slot,
    colour: IDENTITY_COLORS[slot],
    members: new Set(members),
    loading: false,
    failed: false,
    retry: () => undefined,
  }
}

function layerOf(): GroupsLayer {
  const guild = layerGroup('g1', 'Platform guild', 0, ['ana@x.test', 'ben@x.test'])
  const leads = layerGroup('g2', 'CS leads', 2, ['ana@x.test'])
  return {
    active: true,
    own: false,
    deciding: false,
    groups: [guild, leads],
    coloured: ['g1', 'g2'],
    membership: new Map([
      ['ana@x.test', [guild, leads]],
      ['ben@x.test', [guild]],
    ]),
    overlaps: [{ key: 'g1|g2', first: 'Platform guild', second: 'CS leads', count: 1 }],
    rows: [],
    loading: false,
    failed: false,
    error: undefined,
    truncated: false,
    full: false,
    toggle: vi.fn(),
    add: vi.fn(),
    retry: vi.fn(),
  }
}

describe('the Groups highlight on the chart', () => {
  it('names the groups in the card, keeps each dot at its colour slot and fades the others', async () => {
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <ReportingTree
          show="people"
          layer={layerOf()}
          levels={3}
          from={undefined}
          focus={undefined}
          viewer="ana@x.test"
          isAdmin={false}
          onLevels={() => undefined}
          onFrom={() => undefined}
          onFocus={() => undefined}
        />
      </QueryClientProvider>,
    )
    await screen.findByRole('tree', { name: 'Org chart' })
    const ana = screen.getByRole('treeitem', {
      name: 'ana Groups: Platform guild, CS leads',
    })
    expect(screen.getByRole('treeitem', { name: 'ben Group: Platform guild' })).toBeTruthy()
    expect(
      [...ana.querySelectorAll('.org-chart__dot')].map((dot) => dot.hasAttribute('data-empty')),
    ).toEqual([false, true, false])
    expect(screen.getByRole('treeitem', { name: /^cleo/ }).closest('[data-muted]')).toBeTruthy()
    expect(ana.closest('[data-unit]')).toBeNull()
  })
})
