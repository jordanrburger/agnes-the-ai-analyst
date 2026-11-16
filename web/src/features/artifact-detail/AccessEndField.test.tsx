import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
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

  it('shows an Add end date link until someone asks for a date', async () => {
    render(<AccessEndField target="Finance" endsAt={null} onChange={vi.fn()} />)
    expect(screen.queryByLabelText('Access ends for Finance')).toBeNull()
    await userEvent.click(
      screen.getByRole('button', { name: 'Add an access end date for Finance' }),
    )
    expect(screen.getByLabelText('Access ends for Finance')).toHaveFocus()
  })

  it('shows the date and Clear when an end date is set, and collapses after Clear', async () => {
    const onChange = vi.fn()
    const { rerender } = render(
      <AccessEndField target="Finance" endsAt="2026-12-12T23:59:59Z" onChange={onChange} />,
    )
    expect(screen.getByLabelText('Access ends for Finance')).toBeInTheDocument()
    await userEvent.click(
      screen.getByRole('button', { name: 'Clear the access end date for Finance' }),
    )
    expect(onChange).toHaveBeenCalledWith(null)
    rerender(<AccessEndField target="Finance" endsAt={null} onChange={onChange} />)
    expect(
      screen.getByRole('button', { name: 'Add an access end date for Finance' }),
    ).toBeInTheDocument()
  })
})
