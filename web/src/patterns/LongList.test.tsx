import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { LongList } from './LongList'

const ROWS = Array.from({ length: 40 }, (_, i) => `orders_${String(i).padStart(2, '0')}`)

function mount(rows = ROWS) {
  return render(
    <LongList
      rows={rows}
      noun={{ one: 'table', other: 'tables' }}
      matches={(row, term) => row.includes(term)}
      initialCount={10}
    >
      {(visible, state) => (
        <ul data-state={state}>
          {visible.map((row) => (
            <li key={row}>{row}</li>
          ))}
        </ul>
      )}
    </LongList>,
  )
}

describe('LongList', () => {
  it('shows the first rows and expands to all of them', () => {
    mount()
    expect(screen.getAllByRole('listitem')).toHaveLength(10)
    fireEvent.click(screen.getByRole('button', { name: 'Show all 40 tables' }))
    expect(screen.getAllByRole('listitem')).toHaveLength(40)
    expect(screen.getByRole('button', { name: 'Show the first 10' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })

  it('searches every row, not only the visible ones', () => {
    mount()
    fireEvent.change(screen.getByLabelText('Search tables'), { target: { value: 'orders_3' } })
    expect(screen.getAllByRole('listitem')).toHaveLength(10)
    expect(screen.getByRole('status')).toHaveTextContent('10 of 40')
  })

  it('reports nothing found', () => {
    mount()
    fireEvent.change(screen.getByLabelText('Search tables'), { target: { value: 'zzz' } })
    expect(screen.getByRole('list')).toHaveAttribute('data-state', 'nothing_found')
  })

  it('shows a short list as is, without search or toggle', () => {
    mount(ROWS.slice(0, 5))
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('filters by a search term the page owns, without its own search box', () => {
    render(
      <LongList
        rows={ROWS}
        term="orders_1"
        noun={{ one: 'table', other: 'tables' }}
        matches={(row, term) => row.includes(term)}
        initialCount={10}
      >
        {(visible) => (
          <ul>
            {visible.map((row) => (
              <li key={row}>{row}</li>
            ))}
          </ul>
        )}
      </LongList>,
    )
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument()
    expect(screen.getAllByRole('listitem')).toHaveLength(10)
    expect(screen.getByRole('status')).toHaveTextContent('10 of 40')
  })

  it('opens every row when the page expands it', () => {
    render(
      <LongList
        rows={ROWS}
        noun={{ one: 'table', other: 'tables' }}
        matches={(row, term) => row.includes(term)}
        initialCount={10}
        expanded
      >
        {(visible) => (
          <ul>
            {visible.map((row) => (
              <li key={row}>{row}</li>
            ))}
          </ul>
        )}
      </LongList>,
    )
    expect(screen.getAllByRole('listitem')).toHaveLength(40)
  })
})
