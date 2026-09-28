import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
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

function Harness({ data = rows }: { data?: Row[] }) {
  const [term, setTerm] = useState('')
  const [sel, setSel] = useState<FacetSelection>({})
  return (
    <IndexSection<Row>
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
      empty={
        <div className="empty-state">
          <h3>No Data Packages yet</h3>
        </div>
      }
      body={{
        columns: [{ id: 'name', header: 'Package', cell: (r) => r.name }],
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
})
