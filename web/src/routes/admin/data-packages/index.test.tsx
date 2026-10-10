import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

const share = (name: string) => ({
  grant_id: `g-${name}`,
  group_id: `grp-${name}`,
  group_name: name,
  requirement: 'available',
})

const OVERVIEW = {
  packages: [
    {
      id: 'p1',
      name: 'Alpha',
      description: '',
      drilldown_url: '/admin/data-packages/p1',
      category: 'Sales',
      sharing: [],
      source_types: [],
      table_count: 2,
    },
    {
      id: 'p2',
      name: 'Beta',
      description: '',
      drilldown_url: '/admin/data-packages/p2',
      category: null,
      sharing: [share('Analysts')],
      source_types: [],
      table_count: 9,
    },
  ],
  domains: [
    {
      id: 'd1',
      name: 'Onboarding',
      description: '',
      drilldown_url: '/admin/corporate-memory/d1',
      items_count: 4,
      required_count: 0,
      sharing: [],
    },
  ],
  unpackaged_tables: [],
}

beforeEach(() => {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(new Request(input, init).url)
    return url.pathname === '/api/admin/data-packages/overview'
      ? new Response(JSON.stringify(OVERVIEW), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      : new Response('{}', { status: 500 })
  })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function mount(url = '/admin/data-packages') {
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: 'u-me', email: 'ada@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/admin/data-packages',
    routes: [{ path: '/admin/data-packages', spa: true }],
  }
  const history = createMemoryHistory({ initialEntries: [url] })
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RouterProvider router={createAppRouter(bootstrap, api, history)} />
    </QueryClientProvider>,
  )
  return { history }
}

const names = () =>
  screen
    .getAllByRole('row')
    .map((r) => within(r).queryAllByRole('cell')[0]?.textContent ?? '')
    .filter((t) => t !== '')

async function pick(user: ReturnType<typeof userEvent.setup>, label: string, option: string) {
  await user.click(screen.getByRole('button', { name: /^Display/ }))
  await user.click(await screen.findByRole('combobox', { name: label }))
  await user.click(await screen.findByRole('option', { name: option }))
}

describe('data packages: one list grouped by kind', () => {
  it('renders both kinds as sections by default', async () => {
    mount()
    expect(await screen.findByRole('button', { name: /^Data packages/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Memory domains/ })).toBeInTheDocument()
    expect(screen.getAllByRole('table')).toHaveLength(2)
  })

  it('groups one table by sharing, not-shared first, and keeps it in the URL', async () => {
    const user = userEvent.setup()
    const { history } = mount()
    await screen.findByRole('button', { name: /^Data packages/ })
    await pick(user, 'Grouping', 'Sharing')
    await waitFor(() => expect(history.location.search).toContain('group=sharing'))
    expect(screen.getAllByRole('table')).toHaveLength(1)
    expect(screen.getByRole('columnheader', { name: 'Kind' })).toBeInTheDocument()
    const groups = [...document.querySelectorAll('.fbar-grouptoggle')].map((b) => b.textContent)
    expect(groups[0]).toContain('Not shared')
    expect(groups[0]).toContain('2')
    expect(groups[1]).toContain('Shared')
    expect(screen.getAllByRole('cell', { name: 'Data package' })).toHaveLength(2)
    expect(screen.getByRole('cell', { name: 'Memory domain' })).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: '9 tables' })).toBeInTheDocument()
  })

  it('keeps search and filters in the URL, so a reload or a shared link shows the same list', async () => {
    const user = userEvent.setup()
    const { history } = mount('/admin/data-packages?shared=Shared')
    expect(await screen.findByRole('cell', { name: /Beta/ })).toBeInTheDocument()
    expect(screen.queryByRole('cell', { name: /Alpha/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('cell', { name: /Onboarding/ })).not.toBeInTheDocument()
    await user.type(
      screen.getByRole('searchbox', { name: 'Search data packages and memory domains' }),
      'be',
    )
    await waitFor(() => expect(history.location.search).toContain('q=be'))
    expect(history.location.search).toContain('shared=Shared')
  })

  it('ignores a grouping or ordering it does not know', async () => {
    mount('/admin/data-packages?group=bogus&order=nope')
    await screen.findByRole('button', { name: /^Data packages/ })
    expect(screen.getAllByRole('table')).toHaveLength(2)
    expect(screen.queryByText('(changed)')).not.toBeInTheDocument()
  })

  it('reads the grouping and ordering from the URL, and orders within groups', async () => {
    mount('/admin/data-packages?group=none&order=contents')
    await screen.findByRole('columnheader', { name: 'Kind' })
    await screen.findByRole('cell', { name: /Alpha/ })
    expect(names().map((n) => n.split(/Data package|Memory domain/)[0])).toEqual([
      'Beta',
      'Onboarding',
      'Alpha',
    ])
  })

  it('shows the changed dot and resets to kind grouping and name ordering', async () => {
    const user = userEvent.setup()
    const { history } = mount('/admin/data-packages?group=none&order=contents')
    await screen.findByRole('columnheader', { name: 'Kind' })
    await user.click(screen.getByRole('button', { name: /Display.*changed/ }))
    await user.click(await screen.findByRole('button', { name: 'Reset to default' }))
    await waitFor(() => expect(history.location.search).not.toContain('group='))
    expect(history.location.search).not.toContain('order=')
    expect(await screen.findByRole('button', { name: /^Memory domains/ })).toBeInTheDocument()
  })

  it('narrows only the kind that has the filtered category when flat', async () => {
    const user = userEvent.setup()
    mount('/admin/data-packages?group=none')
    await screen.findByRole('cell', { name: /Alpha/ })
    await user.click(screen.getByRole('button', { name: /^Filter/ }))
    await user.click(await screen.findByRole('button', { name: /Category/ }))
    await user.click(await screen.findByRole('checkbox', { name: 'Sales' }))
    await user.click(screen.getByRole('button', { name: 'Done' }))
    const rows = names().map((n) => n.split(/Data package|Memory domain/)[0])
    expect(rows).toEqual(['Alpha', 'Onboarding'])
  })
})
