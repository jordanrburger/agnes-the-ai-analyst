import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { DialogShell } from './DialogShell'

function Harness({ onDismiss = () => {} }: { onDismiss?: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button onClick={() => setOpen(true)}>Open it</button>
      <DialogShell
        open={open}
        title="Make it public?"
        body="Everyone can see it."
        actions={
          <>
            <button onClick={() => setOpen(false)}>Cancel</button>
            <button>Confirm</button>
          </>
        }
        onDismiss={() => {
          onDismiss()
          setOpen(false)
        }}
      >
        <input id="reason" aria-label="Reason" />
      </DialogShell>
    </>
  )
}

describe('DialogShell', () => {
  it('is absent while closed and exposes a named dialog with its description when open', async () => {
    render(<Harness />)
    expect(screen.queryByRole('dialog')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Open it' }))
    const dialog = await screen.findByRole('dialog', { name: 'Make it public?' })
    expect(dialog).toHaveTextContent('Everyone can see it.')
  })

  it('focuses the first action, dismisses on Escape and returns focus to the opener', async () => {
    const onDismiss = vi.fn()
    render(<Harness onDismiss={onDismiss} />)
    const opener = screen.getByRole('button', { name: 'Open it' })
    await userEvent.click(opener)
    await screen.findByRole('dialog')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus())
    await userEvent.keyboard('{Escape}')
    expect(onDismiss).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(opener).toHaveFocus()
  })

  it('asks before Escape discards typed input while unsaved_changes_guard is on', async () => {
    const bootstrap = document.createElement('script')
    bootstrap.id = 'agnes-bootstrap'
    bootstrap.type = 'application/json'
    bootstrap.textContent = JSON.stringify({ switches: { unsaved_changes_guard: true } })
    document.body.append(bootstrap)
    try {
      const onDismiss = vi.fn()
      render(<Harness onDismiss={onDismiss} />)
      await userEvent.click(screen.getByRole('button', { name: 'Open it' }))
      await userEvent.type(await screen.findByRole('textbox', { name: 'Reason' }), 'half done')
      await userEvent.keyboard('{Escape}')
      await screen.findByRole('dialog', { name: 'Discard unsaved changes?' })
      await userEvent.click(screen.getByRole('button', { name: 'Keep editing' }))
      expect(onDismiss).not.toHaveBeenCalled()
      expect(screen.getByRole('textbox', { name: 'Reason' })).toHaveValue('half done')
      await userEvent.keyboard('{Escape}')
      await userEvent.click(await screen.findByRole('button', { name: 'Discard' }))
      expect(onDismiss).toHaveBeenCalledTimes(1)
    } finally {
      bootstrap.remove()
    }
  })
})
