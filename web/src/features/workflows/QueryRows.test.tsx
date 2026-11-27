import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { QueryRows } from './QueryRows'
import { queryResultOf, rowsCaption } from './queryResult'

function output(count: number, truncated = false) {
  return {
    columns: ['part_no', 'qty'],
    rows: Array.from({ length: count }, (_, index) => [`P-${index}`, index]),
    row_count: count,
    truncated,
    sources: ['agnes_table:collection_col_c343_ax_stock_1868d168'],
  }
}

describe('the rows a fixed query read', () => {
  it('reads only the shape of a query result', () => {
    expect(queryResultOf(output(2))).toMatchObject({
      columns: ['part_no', 'qty'],
      truncated: false,
    })
    expect(queryResultOf({ data: [], text: '' })).toBeNull()
    expect(queryResultOf({ columns: [1], rows: [], row_count: 0, sources: [] })).toBeNull()
  })

  it('counts the rows and says when only the first ones are shown or the limit cut them', () => {
    expect(rowsCaption(queryResultOf(output(1))!)).toBe('1 row')
    expect(rowsCaption(queryResultOf(output(340))!)).toBe('340 rows · the first 20 shown')
    expect(rowsCaption(queryResultOf(output(1000, true))!)).toBe(
      '1,000 rows, cut short at the limit · the first 20 shown',
    )
  })

  it('shows the first twenty rows as a table', () => {
    const data = output(25)
    render(<QueryRows result={queryResultOf(data)!} output={data} title="Read the stock" />)
    const table = screen.getByRole('table', { name: 'Rows Read the stock read' })
    expect(within(table).getAllByRole('row')).toHaveLength(21)
    expect(within(table).getByText('P-19')).toBeInTheDocument()
    expect(within(table).queryByText('P-20')).toBeNull()
    expect(screen.getByRole('button', { name: 'Show the step output' })).toBeInTheDocument()
  })
})
