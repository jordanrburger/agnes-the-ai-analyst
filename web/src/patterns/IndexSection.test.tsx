import { fireEvent, render, screen } from '@testing-library/react'
import { useState, type ReactNode } from 'react'
import { describe, expect, it } from 'vitest'
import { IndexSection } from './IndexSection'
import type { FacetSelection } from './facets'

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
        matches: (r, t) => r.name.toLowerCase().includes(t.toLowerCase()),
      }}
      facets={{
        label: 'Filter data packages',
        list: [{ key: 'shared', label: 'Sharing', values: (r) => [r.shared] }],
        selection: sel,
        onChange: setSel,
      }}
      count={{ noun: 'package' }}
      nothingFound={
        below ? <div className="adp-noresults">No packages match these filters.</div> : undefined
      }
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
          nothingFound: 'No packages match these filters.',
        },
      }}
    />
  )
}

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

  it('shows nothing-found when facets leave no rows', () => {
    render(<Harness data={[rows[0]!]} />)
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzz' } })
    expect(screen.getByText('No packages match these filters.')).toBeTruthy()
  })

  it('keeps the head but swaps toolbar and table for the empty state', () => {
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
    expect(wrap.querySelector('table + .adp-noresults')).toBeTruthy()
    expect(wrap.querySelectorAll('tbody tr')).toHaveLength(0)
    expect(screen.getByRole('columnheader', { name: 'Package' })).toBeTruthy()
  })

  it("keeps the body's own footer, and yields it to nothingFound only while that shows", () => {
    const { container } = render(
      <Harness data={[rows[0]!]} below footer={<p className="pkg-foot">Footer</p>} />,
    )
    expect(container.querySelector('.data-table-wrap .pkg-foot')).toBeTruthy()
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzz' } })
    expect(container.querySelector('.pkg-foot')).toBeNull()
    expect(container.querySelector('.adp-noresults')).toBeTruthy()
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
