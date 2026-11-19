import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { Profiler } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ReportingTree } from './ReportingTree'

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
  }
}

const NODES = [
  node('person:ceo', null, 3),
  node('person:ana', 'person:ceo', 1),
  node('person:ben', 'person:ceo', 0),
  node('person:cleo', 'person:ceo', 0),
  node('person:dan', 'person:ana', 0),
]

vi.mock('../../api/sessionExpiry', () => ({
  sessionFetch: vi.fn(async (path: string) => {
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
  it('settles instead of re-rendering in a loop, so typing in Find a person keeps the page up', async () => {
    const errors = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    let commits = 0
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <Profiler id="tree" onRender={() => (commits += 1)}>
          <ReportingTree
            show="people"
            layout="chart"
            levels={3}
            from={undefined}
            focus={undefined}
            viewer="ana@x.test"
            isAdmin={false}
            onShow={() => undefined}
            onLayout={() => undefined}
            onLevels={() => undefined}
            onFrom={() => undefined}
            onFocus={() => undefined}
            onFind={() => undefined}
          />
        </Profiler>
      </QueryClientProvider>,
    )
    await screen.findByRole('tree', { name: 'Reporting lines' })
    fireEvent.click(screen.getByRole('button', { name: 'Expand all' }))
    await new Promise((done) => setTimeout(done, 100))
    const settled = commits
    await new Promise((done) => setTimeout(done, 300))
    expect(commits - settled).toBeLessThan(5)
    fireEvent.change(screen.getByRole('combobox', { name: 'Find a person' }), {
      target: { value: 'Lena Esk' },
    })
    expect(screen.getByRole('tree', { name: 'Reporting lines' })).toBeTruthy()
    const depth = errors.mock.calls.filter((call) =>
      String(call[0]).includes('Maximum update depth'),
    )
    expect(depth).toEqual([])
  })
})
