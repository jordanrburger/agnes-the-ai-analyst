import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ConfirmAction } from './ConfirmAction'
import { ResultDialog } from './ResultDialog'

describe('ConfirmAction content', () => {
  it('renders block content between the description and the actions', () => {
    render(
      <ConfirmAction
        open
        title="Freeze?"
        body="Scope"
        confirmLabel="Freeze"
        busy={false}
        onCancel={() => {}}
        onConfirm={() => {}}
      >
        <section aria-label="What stops">Every purchase</section>
      </ConfirmAction>,
    )
    const dialog = screen.getByRole('dialog', { name: 'Freeze?' })
    expect(within(dialog).getByRole('region', { name: 'What stops' })).toHaveTextContent(
      'Every purchase',
    )
    expect(within(dialog).getByText('Scope')).toBeInTheDocument()
  })

  it('keeps confirm disabled until the caller allows it', () => {
    const { rerender } = render(
      <ConfirmAction
        open
        title="Freeze?"
        confirmLabel="Freeze"
        busy={false}
        confirmDisabled
        onCancel={() => {}}
        onConfirm={() => {}}
      />,
    )
    expect(screen.getByRole('button', { name: 'Freeze' })).toBeDisabled()
    rerender(
      <ConfirmAction
        open
        title="Freeze?"
        confirmLabel="Freeze"
        busy={false}
        onCancel={() => {}}
        onConfirm={() => {}}
      />,
    )
    expect(screen.getByRole('button', { name: 'Freeze' })).toBeEnabled()
  })
})

describe('ResultDialog', () => {
  it('shows the outcome and focuses its one close button', () => {
    render(
      <ResultDialog title="Wallet frozen" onClose={() => {}}>
        <p>Remaining Exposure after the action</p>
      </ResultDialog>,
    )
    const dialog = screen.getByRole('dialog', { name: 'Wallet frozen' })
    expect(within(dialog).getByText('Remaining Exposure after the action')).toBeInTheDocument()
    expect(within(dialog).getAllByRole('button')).toHaveLength(1)
    expect(within(dialog).getByRole('button', { name: 'Close' })).toHaveFocus()
  })

  it('closes on the button, Escape and the backdrop', async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    render(
      <ResultDialog title="Done" closeLabel="Got it" onClose={onClose}>
        <p>ok</p>
      </ResultDialog>,
    )
    const dialog = screen.getByRole('dialog', { name: 'Done' })
    await user.click(within(dialog).getByRole('button', { name: 'Got it' }))
    await user.keyboard('{Escape}')
    await user.click(dialog)
    expect(onClose).toHaveBeenCalledTimes(3)
  })
})
