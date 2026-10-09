import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { IndexBody } from './IndexBody'

interface Row {
  id: string
  name: string
}

const rows: Row[] = [
  { id: 'a', name: 'Alpha' },
  { id: 'b', name: 'Beta' },
]

describe('IndexBody selected row', () => {
  it('explains an empty search result when the page names no message', () => {
    render(
      <IndexBody<Row>
        columns={[{ id: 'name', header: 'Name', cell: (row: Row) => row.name }]}
        rows={[]}
        rowKey={(row: Row) => row.id}
        state="nothing_found"
        messages={{ loading: 'Loading', empty: 'Empty' }}
      />,
    )
    expect(screen.getByText('Nothing matches this search.')).toBeInTheDocument()
  })

  it('marks the selected row in the table and in cards', () => {
    const props = {
      columns: [{ id: 'name', header: 'Name', cell: (row: Row) => row.name }],
      rows,
      rowKey: (row: Row) => row.id,
      state: 'ready' as const,
      messages: { loading: 'Loading', empty: 'Empty' },
      selectedKey: 'b',
      onRowActivate: () => undefined,
      card: (row: Row) => row.name,
    }
    const { rerender } = render(<IndexBody<Row> {...props} />)
    expect(screen.getByText('Beta').closest('tr')).toHaveClass('is-selected')
    expect(screen.getByText('Alpha').closest('tr')).not.toHaveClass('is-selected')
    rerender(<IndexBody<Row> {...props} view="cards" />)
    expect(screen.getByText('Beta').closest('article')).toHaveClass('is-selected')
  })
})
