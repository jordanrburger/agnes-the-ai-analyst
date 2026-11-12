import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { AccessEndField } from './AccessEndField'

const END = '2099-06-01T00:00:00+02:00'

describe('AccessEndField', () => {
  it('keeps Clear off for a group whose end may only move earlier', () => {
    render(
      <AccessEndField
        target="Board"
        endsAt={END}
        latest={END}
        latestReason="Only a group you can share with can get a later end date or no end date."
        onChange={vi.fn()}
      />,
    )
    expect(
      screen.getByRole('button', { name: 'Clear the access end date for Board' }),
    ).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByText('Access ends')).toBeInTheDocument()
  })

  it('lets Clear remove the end of a group the owner can share with', () => {
    render(<AccessEndField target="Finance" endsAt={END} onChange={vi.fn()} />)
    expect(
      screen.getByRole('button', { name: 'Clear the access end date for Finance' }),
    ).not.toHaveAttribute('aria-disabled', 'true')
  })
})
