import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ListRow } from './ListRow'

describe('ListRow', () => {
  it('shows its title and meta and fires on click', () => {
    const onClick = vi.fn()
    render(<ListRow title="Weekly digest" meta="2:14 PM" onClick={onClick} />)
    expect(screen.getByText('2:14 PM')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /Weekly digest/ }))
    expect(onClick).toHaveBeenCalledTimes(1)
  })

  it('is pressed when selected, or selected as an option in a listbox', () => {
    const { rerender } = render(<ListRow title="Row" selected />)
    expect(screen.getByRole('button')).toHaveAttribute('aria-pressed', 'true')
    rerender(<ListRow title="Row" selected role="option" />)
    expect(screen.getByRole('option')).toHaveAttribute('aria-selected', 'true')
  })

  it('marks the large size on the row for resource lists', () => {
    const { container } = render(<ListRow size="large" title="Finance ledger" sub="Finance" />)
    expect(container.querySelector('.list-row')).toHaveAttribute('data-size', 'large')
  })

  it('reports expanded', () => {
    render(<ListRow title="Fold" expanded />)
    expect(screen.getByRole('button')).toHaveAttribute('aria-expanded', 'true')
  })

  it('keeps an action beside the row button, not inside it', () => {
    render(<ListRow title="Schedule" action={<button type="button">Run now</button>} />)
    const row = screen.getByRole('button', { name: /Schedule/ })
    expect(row.contains(screen.getByRole('button', { name: 'Run now' }))).toBe(false)
  })

  it('is not a button when it opens nothing', () => {
    render(<ListRow title="Static" interactive={false} />)
    expect(screen.queryByRole('button')).toBeNull()
    expect(screen.getByText('Static')).toBeTruthy()
  })
})
