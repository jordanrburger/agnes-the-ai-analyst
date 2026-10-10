import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Note } from './Note'

describe('Note', () => {
  it('renders its body as before when there is no heading', () => {
    const { container } = render(<Note tone="warn">Plain warning</Note>)
    expect(container.firstChild).not.toHaveClass('note--headed')
    expect(screen.getByText('Plain warning')).toBeInTheDocument()
  })

  it('leads with an icon and a heading when given one', () => {
    const { container } = render(
      <Note tone="warn" heading="Watch out for">
        Amounts are in the deal currency.
      </Note>,
    )
    expect(container.firstChild).toHaveClass('note--headed')
    expect(screen.getByText('Watch out for')).toHaveClass('note__heading')
    expect(container.querySelector('.note__icon')).toHaveAttribute('aria-hidden', 'true')
  })

  it('renders a link action as an inline text link', () => {
    render(
      <Note tone="neutral" action={{ label: 'Open it', href: '/x' }}>
        Body
      </Note>,
    )
    expect(screen.getByRole('link', { name: 'Open it' })).toHaveAttribute('href', '/x')
  })
})
