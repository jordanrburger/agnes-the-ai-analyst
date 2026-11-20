import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { changeSummary, newModel, setPersonEnds } from '../share-dialog/model'
import { AccessEndField } from './AccessEndField'

const END = '2099-06-01T00:00:00+02:00'

describe('AccessEndField', () => {
  it('keeps Clear off for a group whose end may only move earlier', async () => {
    render(
      <AccessEndField
        target="Board"
        endsAt={END}
        latest={END}
        latestReason="Only a group you can share with can get a later end date or no end date."
        onChange={vi.fn()}
      />,
    )
    await userEvent.click(
      screen.getByRole('button', { name: /^Change the access end date for Board/ }),
    )
    expect(
      screen.getByRole('button', { name: 'Clear the access end date for Board' }),
    ).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByText('Access ends')).toBeInTheDocument()
  })

  it('lets Clear remove the end of a group the owner can share with', async () => {
    render(<AccessEndField target="Finance" endsAt={END} onChange={vi.fn()} />)
    await userEvent.click(
      screen.getByRole('button', { name: /^Change the access end date for Finance/ }),
    )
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
    expect(screen.getByLabelText('Access ends for Finance')).toContainElement(
      document.activeElement as HTMLElement,
    )
  })

  it('shows the date and Clear when an end date is set, and collapses after Clear', async () => {
    const onChange = vi.fn()
    const { rerender } = render(
      <AccessEndField target="Finance" endsAt={END} onChange={onChange} />,
    )
    expect(screen.queryByLabelText('Access ends for Finance')).toBeNull()
    await userEvent.click(
      screen.getByRole('button', { name: /^Change the access end date for Finance/ }),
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
  it('shows a set date as an Until chip instead of the date field', () => {
    render(<AccessEndField target="Finance" endsAt={END} onChange={vi.fn()} />)
    expect(
      screen.getByRole('button', { name: /^Change the access end date for Finance/ }),
    ).toHaveTextContent(/^Until /)
  })

  it('shows a plain chip without a change button when the field is off', () => {
    render(
      <AccessEndField
        target="Finance"
        endsAt={END}
        disabled
        disabledReason="Only the owner can change it."
        onChange={vi.fn()}
      />,
    )
    expect(screen.getByText(/^Until /)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Change the access end date/ })).toBeNull()
  })

  it('offers Give access again on an ended grant and opens the date field', async () => {
    const changes: (string | null)[] = []
    function Held() {
      const [endsAt, setEndsAt] = useState<string | null>('2020-11-03T00:00:00Z')
      return (
        <AccessEndField
          target="Eva"
          endsAt={endsAt}
          onChange={(next) => {
            changes.push(next)
            setEndsAt(next)
          }}
        />
      )
    }
    render(<Held />)
    expect(screen.getByText(/^Access ended /)).toBeInTheDocument()
    expect(screen.queryByLabelText('Access ends for Eva')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Give access again to Eva' }))
    expect(changes).toEqual([null])
    expect(screen.getByLabelText('Access ends for Eva')).toContainElement(
      document.activeElement as HTMLElement,
    )
  })

  it('keeps Give access again off for a group whose end may only move earlier', () => {
    render(
      <AccessEndField
        target="Board"
        endsAt="2020-11-03T00:00:00Z"
        latest="2020-11-03T00:00:00Z"
        latestReason="Only a group you can share with can get a later end date or no end date."
        onChange={vi.fn()}
      />,
    )
    expect(screen.getByRole('button', { name: 'Give access again to Board' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })

  it('counts Give access again as an unsaved end date change', async () => {
    const past = '2020-01-01T00:00:00+00:00'
    const onChange = vi.fn()
    render(<AccessEndField target="Ana" endsAt={past} onChange={onChange} />)
    await userEvent.click(screen.getByRole('button', { name: 'Give access again to Ana' }))
    expect(onChange).toHaveBeenCalledWith(null)
    const model = newModel({ resourceType: 'artifact', resourceId: 'x1', editPeople: true }, [], {
      group_ids: [],
      users: [{ user_id: 'u1', email: 'ana@x.io', name: 'Ana', level: 'read', ends_at: past }],
    })
    expect(changeSummary(model).dirty).toBe(false)
    const summary = changeSummary(setPersonEnds(model, 'u1', null))
    expect(summary.dirty).toBe(true)
    expect(summary.text).toBe('Saving changes 1 access end date.')
  })

  describe('opened from a row menu', () => {
    function Controlled({ start }: { start: string | null }) {
      const [endsAt, setEndsAt] = useState<string | null>(start)
      const [open, setOpen] = useState(false)
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            Open the date
          </button>
          <span data-testid="value">{endsAt ?? 'none'}</span>
          <AccessEndField
            target="Ann"
            endsAt={endsAt}
            open={open}
            onOpenChange={setOpen}
            onChange={setEndsAt}
          />
        </>
      )
    }

    it('shows nothing until asked, and Cancel closes it again', async () => {
      render(<Controlled start={null} />)
      expect(screen.queryByText('Add end date')).toBeNull()
      expect(screen.queryByLabelText('Access ends for Ann')).toBeNull()
      await userEvent.click(screen.getByRole('button', { name: 'Open the date' }))
      await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
      expect(screen.queryByLabelText('Access ends for Ann')).toBeNull()
    })

    it('offers Cancel on a set date and keeps the date', async () => {
      render(<Controlled start={END} />)
      await userEvent.click(
        screen.getByRole('button', { name: /^Change the access end date for Ann/ }),
      )
      await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
      expect(screen.getByTestId('value')).toHaveTextContent(END)
    })

    it('puts an ended date back when Give access again is cancelled', async () => {
      const ended = '2020-01-01T00:00:00+00:00'
      render(<Controlled start={ended} />)
      await userEvent.click(screen.getByRole('button', { name: 'Give access again to Ann' }))
      expect(screen.getByTestId('value')).toHaveTextContent('none')
      await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
      expect(screen.getByTestId('value')).toHaveTextContent(ended)
    })
  })
})
