import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ResultTable } from './ResultTable'

describe('ResultTable', () => {
  it('renders query results with null and nested values as text', () => {
    render(
      <ResultTable
        label="Preview"
        columns={['id', 'note', 'meta']}
        rows={[[1, null, { a: 1 }]]}
        caption="1 of 2 rows visible"
      />,
    )
    const table = screen.getByRole('table', { name: 'Preview' })
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((th) => th.textContent),
    ).toEqual(['id', 'note', 'meta'])
    const cells = within(table).getAllByRole('cell')
    expect(cells.map((td) => td.textContent)).toEqual(['1', 'null', '{"a":1}'])
    expect(cells[1]).toHaveAttribute('data-null', 'true')
    expect(screen.getByText('1 of 2 rows visible')).toBeInTheDocument()
  })

  it('marks changed cells for screen readers too', () => {
    render(
      <ResultTable
        label="Preview"
        columns={['email']}
        rows={[['x@y'], ['z@w']]}
        changed={(row) => row === 1}
        changedLabel="masked"
      />,
    )
    const cells = screen.getAllByRole('cell')
    expect(cells[0]).not.toHaveAttribute('data-changed')
    expect(cells[1]).toHaveAttribute('data-changed', 'true')
    expect(cells[1]).toHaveTextContent('z@w (masked)')
  })

  it('shows the empty message instead of a table when there are no rows', () => {
    render(<ResultTable label="Preview" columns={['id']} rows={[]} empty="Sees no rows." />)
    expect(screen.queryByRole('table')).toBeNull()
    expect(screen.getByText('Sees no rows.')).toBeInTheDocument()
  })
})
