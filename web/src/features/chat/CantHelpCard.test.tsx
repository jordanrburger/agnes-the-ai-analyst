import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CantHelpCard } from './CantHelpCard'

const ACTIONS = ['Show headcount by team instead', 'Ask an admin to connect payroll', 'Extra']

const renderCard = (disabled = false) => {
  const onPick = vi.fn()
  const view = render(
    <CantHelpCard
      reason="Payroll isn't connected"
      actions={ACTIONS}
      disabled={disabled}
      onPick={onPick}
    />,
  )
  const card = view.container.querySelector<HTMLElement>('[data-quick-card]')!
  delete card.dataset.quickArmsAt
  return { onPick, card }
}

describe.each([
  ['classic', undefined],
  ['next', 'next'],
])('CantHelpCard (%s look)', (_name, look) => {
  afterEach(() => {
    delete document.documentElement.dataset.look
  })

  const setLook = () => {
    if (look) document.documentElement.dataset.look = look
  }

  it('shows the reason and only the first two actions with their keys', () => {
    setLook()
    renderCard()
    expect(screen.getByRole('group', { name: "Can't help: Payroll isn't connected" })).toHaveFocus()
    expect(screen.getByText("Payroll isn't connected")).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Show headcount by team instead' })).toHaveAttribute(
      'aria-keyshortcuts',
      '1',
    )
    expect(screen.getByRole('button', { name: 'Ask an admin to connect payroll' })).toHaveAttribute(
      'aria-keyshortcuts',
      '2',
    )
    expect(screen.queryByRole('button', { name: 'Extra' })).not.toBeInTheDocument()
  })

  it('picks an action by click and by keys 1 and 2', async () => {
    setLook()
    const { onPick, card } = renderCard()
    await userEvent.click(screen.getByRole('button', { name: 'Ask an admin to connect payroll' }))
    expect(onPick).toHaveBeenLastCalledWith('Ask an admin to connect payroll')
    fireEvent.keyDown(card, { key: '1', code: 'Digit1' })
    expect(onPick).toHaveBeenLastCalledWith('Show headcount by team instead')
    fireEvent.keyDown(card, { key: '2', code: 'Digit2' })
    expect(onPick).toHaveBeenLastCalledWith('Ask an admin to connect payroll')
    fireEvent.keyDown(card, { key: '3', code: 'Digit3' })
    expect(onPick).toHaveBeenCalledTimes(3)
  })

  it('ignores keys while the conversation is paused', () => {
    setLook()
    const { onPick, card } = renderCard(true)
    fireEvent.keyDown(card, { key: '1', code: 'Digit1' })
    expect(onPick).not.toHaveBeenCalled()
  })
})

describe('CantHelpCard look', () => {
  afterEach(() => {
    delete document.documentElement.dataset.look
  })

  it('uses the grey inline notice in the new look', () => {
    document.documentElement.dataset.look = 'next'
    const { card } = renderCard()
    expect(card.querySelector('.chat-notice[data-tone="info"]')).not.toBeNull()
  })

  it('keeps the classic card outside the new look', () => {
    const { card } = renderCard()
    expect(card.querySelector('.chat-notice')).toBeNull()
    expect(screen.getByText("Can't help with this")).toBeInTheDocument()
  })
})
