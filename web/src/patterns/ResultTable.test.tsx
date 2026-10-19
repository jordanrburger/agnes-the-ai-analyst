import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ResultTable } from './ResultTable'

describe('ResultTable', () => {
  it('renders each row of a query result under its columns', () => {
    render(<ResultTable label="Preview" columns={['id', 'meta']} rows={[[1, { a: 1 }]]} />)
    const table = screen.getByRole('table', { name: 'Preview' })
    expect(within(table).getAllByRole('columnheader')).toHaveLength(2)
    expect(
      within(table)
        .getAllByRole('cell')
        .map((td) => td.textContent),
    ).toEqual(['1', '{"a":1}'])
  })

  it('names a changed cell for screen readers', () => {
    render(
      <ResultTable
        label="Preview"
        columns={['email']}
        rows={[['x@y'], ['z@w']]}
        changed={(row) => row === 1}
        changedLabel="masked"
      />,
    )
    const [plain, changed] = screen.getAllByRole('cell')
    expect(plain).not.toHaveTextContent('masked')
    expect(changed).toHaveTextContent('masked')
  })

  it('draws no table for an empty result', () => {
    render(<ResultTable label="Preview" columns={['id']} rows={[]} />)
    expect(screen.queryByRole('table')).toBeNull()
  })
})
