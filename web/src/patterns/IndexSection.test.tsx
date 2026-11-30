import { fireEvent, render, screen, within } from '@testing-library/react'
import { useState, type ReactNode } from 'react'
import { describe, expect, it } from 'vitest'
import { IndexSection } from './IndexSection'
import type { FacetSelection } from './facets'

const NOTHING_FOUND = 'No packages match these filters.'

interface Row {
  id: string
  name: string
  shared: string
}
const ok = (data: Row[]) => ({ data, isPending: false, isError: false })
const rows: Row[] = [
  { id: '1', name: 'Revenue', shared: 'Shared' },
  { id: '2', name: 'Churn', shared: 'Not shared' },
]

function Harness({
  data = rows,
  below = false,
  footer,
}: {
  data?: Row[]
  below?: boolean
  footer?: ReactNode
}) {
  const [term, setTerm] = useState('')
  const [sel, setSel] = useState<FacetSelection>({})
  return (
    <IndexSection<Row>
      className="adp-section"
      title="Data Packages"
      actions={<a href="/admin/data-packages/new?from=admin">+ New package</a>}
      query={ok(data)}
      toolbarLabel="Search and filter data packages"
      search={{
        label: 'Search data packages',
        placeholder: 'Search packages…',
        value: term,
        onChange: setTerm,
        searchText: (r) => [r.name, r.shared],
      }}
      facets={{
        label: 'Filter data packages',
        list: [{ key: 'shared', label: 'Sharing', values: (r) => [r.shared] }],
        selection: sel,
        onChange: setSel,
      }}
      count={{ noun: 'package' }}
      nothingFound={below ? NOTHING_FOUND : undefined}
      empty={
        <div className="empty-state">
          <h3>No Data Packages yet</h3>
        </div>
      }
      body={{
        columns: [
          {
            id: 'name',
            header: 'Package',
            cell: (r) => r.name,
            headClassName: 'adp-cell--pkg',
            col: { className: 'adp-col--pkg' },
          },
        ],
        tableExtraClassName: 'adp-table',
        footer,
        rowKey: (r) => r.id,
        messages: {
          loading: 'Loading…',
          empty: 'None',
          nothingFound: NOTHING_FOUND,
        },
      }}
    />
  )
}

describe('IndexSection — custom results body', () => {
  function Custom({ data }: { data: Row[] }) {
    const [term, setTerm] = useState('')
    return (
      <IndexSection<Row>
        title="Features"
        query={ok(data)}
        search={{
          label: 'Search features',
          value: term,
          onChange: setTerm,
          searchText: (r) => [r.name],
        }}
        count={{ noun: 'feature' }}
        nothingFound="Nothing matches."
        body={{
          results: (list) => (
            <ul aria-label="feature list">
              {list.map((r) => (
                <li key={r.id}>{r.name}</li>
              ))}
            </ul>
          ),
          messages: { loading: 'Loading…', empty: 'None', nothingFound: 'Nothing matches.' },
        }}
      />
    )
  }

  it('renders the caller body for the filtered rows under the normal toolbar and count', () => {
    render(<Custom data={rows} />)
    expect(
      within(screen.getByRole('list', { name: 'feature list' })).getAllByRole('listitem'),
    ).toHaveLength(2)
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'rev' } })
    expect(screen.queryByText('Churn')).toBeNull()
    expect(screen.getByText('1 of 2 features')).toBeTruthy()
  })

  it('falls back to the shared empty and nothing-found states', () => {
    render(<Custom data={rows} />)
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzz' } })
    expect(screen.queryByRole('list', { name: 'feature list' })).toBeNull()
    expect(screen.getByText('Nothing matches.')).toBeTruthy()
  })
})

describe('IndexSection', () => {
  it('renders head, toolbar, count and rows', () => {
    render(<Harness />)
    expect(screen.getByRole('heading', { name: 'Data Packages' })).toBeTruthy()
    expect(screen.getByRole('link', { name: '+ New package' })).toBeTruthy()
    expect(screen.getByRole('searchbox', { name: 'Search data packages' })).toBeTruthy()
    expect(screen.getByText('2 packages')).toBeTruthy()
    expect(screen.getByText('Revenue')).toBeTruthy()
  })

  it('narrows by search and counts "V of N"', () => {
    render(<Harness />)
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'rev' } })
    expect(screen.queryByText('Churn')).toBeNull()
    expect(screen.getByText('1 of 2 packages')).toBeTruthy()
  })

  it('list-quick-filter: ignores case and accents and requires every word', () => {
    const accented: Row[] = [
      { id: '1', name: 'Sdílené tržby', shared: 'Shared' },
      { id: '2', name: 'Soukromé tržby', shared: 'Not shared' },
    ]
    render(<Harness data={accented} />)
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'SDILENE trzby' } })
    expect(screen.getByText('Sdílené tržby')).toBeTruthy()
    expect(screen.queryByText('Soukromé tržby')).toBeNull()
    expect(screen.getByText('1 of 2 packages')).toBeTruthy()
  })

  it('list-quick-filter: searches every field the row names, then shows all once cleared', () => {
    render(<Harness />)
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'churn not' } })
    expect(screen.queryByText('Revenue')).toBeNull()
    expect(screen.getByText('Churn')).toBeTruthy()
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: '' } })
    expect(screen.getByText('Revenue')).toBeTruthy()
    expect(screen.getByText('2 packages')).toBeTruthy()
  })

  it('list-quick-filter: leaves a server-searched section to its query', () => {
    render(
      <IndexSection<Row>
        title="Data Packages"
        query={ok(rows)}
        search={{ label: 'Search data packages', value: 'zzz', onChange: () => {}, server: true }}
        body={{
          columns: [{ id: 'name', header: 'Package', cell: (r) => r.name }],
          rowKey: (r) => r.id,
          messages: { loading: '', empty: '', nothingFound: 'Nothing', failed: '' },
        }}
      />,
    )
    expect(screen.getByText('Revenue')).toBeTruthy()
    expect(screen.queryByText('Nothing')).toBeNull()
  })

  it('keeps a failed server search editable', () => {
    render(
      <IndexSection<Row>
        title="Data Packages"
        query={{ data: undefined, isPending: false, isError: true, error: new Error('down') }}
        search={{ label: 'Search data packages', value: 'zzz', onChange: () => {}, server: true }}
        body={{
          columns: [{ id: 'name', header: 'Package', cell: (r) => r.name }],
          rowKey: (r) => r.id,
          messages: { loading: '', empty: '', failed: 'Failed to load' },
        }}
      />,
    )
    expect(screen.getByRole('searchbox')).toHaveValue('zzz')
    expect(screen.getByText('Failed to load')).toBeTruthy()
  })

  it('shows nothing-found when facets leave no rows', () => {
    render(<Harness data={[rows[0]!]} />)
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzz' } })
    expect(screen.getByText(NOTHING_FOUND)).toBeTruthy()
  })

  it('empty-collection-hides-controls: keeps the head but swaps toolbar and table for the empty state', () => {
    render(<Harness data={[]} />)
    expect(screen.getByRole('heading', { name: 'Data Packages' })).toBeTruthy()
    expect(screen.getByRole('link', { name: '+ New package' })).toBeTruthy()
    expect(screen.queryByRole('searchbox')).toBeNull()
    expect(screen.getByRole('heading', { name: 'No Data Packages yet' })).toBeTruthy()
  })

  it('puts a nothingFound slot under the table, keeping the header row', () => {
    const { container } = render(<Harness data={[rows[0]!]} below />)
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzz' } })
    const wrap = container.querySelector('.data-table-wrap')!
    expect(within(wrap as HTMLElement).getByText(NOTHING_FOUND)).toBeTruthy()
    expect(wrap.querySelectorAll('tbody tr')).toHaveLength(0)
    expect(screen.getByRole('columnheader', { name: 'Package' })).toBeTruthy()
  })

  it('empty-state-next-step: nothing found offers clearing the search and filters', () => {
    render(<Harness data={rows} below />)
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzz' } })
    fireEvent.click(screen.getAllByRole('button', { name: /clear/i }).at(-1)!)
    expect((screen.getByRole('searchbox') as HTMLInputElement).value).toBe('')
    expect(screen.queryByText(NOTHING_FOUND)).toBeNull()
  })

  it("keeps the body's own footer, and yields it to nothingFound only while that shows", () => {
    const { container } = render(
      <Harness data={[rows[0]!]} below footer={<p className="pkg-foot">Footer</p>} />,
    )
    expect(container.querySelector('.data-table-wrap .pkg-foot')).toBeTruthy()
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzz' } })
    expect(container.querySelector('.pkg-foot')).toBeNull()
    expect(screen.getByText(NOTHING_FOUND)).toBeTruthy()
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: '' } })
    expect(container.querySelector('.pkg-foot')).toBeTruthy()
  })

  it('passes page class hooks through to the section, table, colgroup and headers', () => {
    const { container } = render(<Harness />)
    expect(container.querySelector('section')!.className).toBe('index-section adp-section')
    expect(container.querySelector('table')!.className).toBe('data-table adp-table')
    expect(container.querySelector('colgroup > col.adp-col--pkg')).toBeTruthy()
    expect(container.querySelector('th.adp-cell--pkg')).toBeTruthy()
  })
})

function ServerHarness() {
  const [term, setTerm] = useState('')
  const [onlyShared, setOnlyShared] = useState(false)
  const served = rows.filter(
    (r) =>
      r.name.toLowerCase().includes(term.trim().toLowerCase()) &&
      (!onlyShared || r.shared === 'Shared'),
  )
  return (
    <IndexSection<Row>
      title="People"
      query={ok(served)}
      search={{ label: 'Search people', value: term, onChange: setTerm, server: true }}
      filter={{
        control: (
          <button type="button" onClick={() => setOnlyShared((v) => !v)}>
            Shared only
          </button>
        ),
        active: onlyShared,
      }}
      count={{ text: <b>{`${served.length} shown`}</b> }}
      empty={<p>No people yet</p>}
      body={{
        columns: [{ id: 'name', header: 'Name', cell: (r) => r.name }],
        rowKey: (r) => r.id,
        messages: { loading: 'Loading…', empty: 'None', nothingFound: `No matches for "${term}"` },
      }}
    />
  )
}

describe('IndexSection with server-side narrowing', () => {
  it('renders the page-supplied count text and the filter control', () => {
    render(<ServerHarness />)
    expect(screen.getByText('2 shown')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Shared only' })).toBeTruthy()
  })

  it('empty-collection-hides-controls: keeps the toolbar and shows nothing-found when a server search returns no rows', () => {
    render(<ServerHarness />)
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzz' } })
    expect(screen.getByRole('searchbox', { name: 'Search people' })).toBeTruthy()
    expect(screen.getByText('No matches for "zzz"')).toBeTruthy()
    expect(screen.queryByText('No people yet')).toBeNull()
  })

  it('does not filter rows the server already narrowed', () => {
    render(<ServerHarness />)
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'rev' } })
    expect(screen.getByText('Revenue')).toBeTruthy()
    expect(screen.getByText('1 shown')).toBeTruthy()
  })

  it('empty-collection-hides-controls: treats an active filter as a narrowing, not an empty list', () => {
    render(<ServerHarness />)
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'churn' } })
    fireEvent.click(screen.getByRole('button', { name: 'Shared only' }))
    expect(screen.getByRole('button', { name: 'Shared only' })).toBeTruthy()
    expect(screen.queryByText('No people yet')).toBeNull()
  })
})
