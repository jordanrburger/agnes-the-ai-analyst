import { fireEvent, render, screen } from '@testing-library/react'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import { AskPalette } from './AskPalette'

beforeAll(() => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.setAttribute('open', '')
  }
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.removeAttribute('open')
  }
})

describe('AskPalette', () => {
  it('sends the question and links to the full chat', () => {
    const onSubmit = vi.fn()
    render(<AskPalette open onClose={() => {}} onSubmit={onSubmit} />)
    const input = screen.getByRole('textbox', { name: 'Ask Agnes' })
    fireEvent.change(input, { target: { value: 'Revenue last week?' } })
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onSubmit).toHaveBeenCalledWith('Revenue last week?')
    expect(screen.getByRole('link', { name: 'Open full chat' }).getAttribute('href')).toBe('/chat')
  })

  it('closes on Escape', () => {
    const onClose = vi.fn()
    const { container } = render(<AskPalette open onClose={onClose} onSubmit={() => {}} />)
    fireEvent(
      container.querySelector('dialog') as HTMLDialogElement,
      new Event('cancel', { cancelable: true }),
    )
    expect(onClose).toHaveBeenCalled()
  })
})
