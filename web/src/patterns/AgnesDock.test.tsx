import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { DockLauncher, embeddedDockShortcut, useDockShortcut } from './AgnesDock'

function Shortcut({ toggle }: { toggle: () => void }) {
  useDockShortcut(true, toggle)
  return null
}

describe('Agnes dock', () => {
  it('toggles on Cmd+J, from an embedded page too, but not behind a modal', () => {
    const toggle = vi.fn()
    render(<Shortcut toggle={toggle} />)
    fireEvent.keyDown(window, { key: 'j', code: 'KeyJ', metaKey: true })
    expect(toggle).toHaveBeenCalledTimes(1)
    window.dispatchEvent(
      new MessageEvent('message', {
        data: { type: embeddedDockShortcut },
        origin: window.location.origin,
      }),
    )
    expect(toggle).toHaveBeenCalledTimes(2)
    window.dispatchEvent(
      new MessageEvent('message', {
        data: { type: embeddedDockShortcut },
        origin: 'https://x.test',
      }),
    )
    expect(toggle).toHaveBeenCalledTimes(2)
    const modal = document.createElement('div')
    modal.setAttribute('aria-modal', 'true')
    document.body.append(modal)
    fireEvent.keyDown(window, { key: 'j', code: 'KeyJ', metaKey: true })
    expect(toggle).toHaveBeenCalledTimes(2)
    modal.remove()
  })

  it('opens with the letter typed on the folded field already in the box', async () => {
    const onAsk = vi.fn()
    render(<DockLauncher askLabel="Ask Agnes about Finance Overview…" onAsk={onAsk} />)
    const field = screen.getByRole('button', { name: 'Ask Agnes about Finance Overview…' })
    field.focus()
    fireEvent.keyDown(field, { key: 'W' })
    expect(onAsk).toHaveBeenCalledWith('W')
    fireEvent.click(field)
    expect(onAsk).toHaveBeenLastCalledWith()
  })

  it('says when an answer is still coming, and what needs you first', () => {
    const { rerender } = render(
      <DockLauncher
        askLabel="Ask something new…"
        onAsk={() => undefined}
        resume={{
          title: 'Revenue May to June',
          waiting: null,
          busy: true,
          onOpen: () => undefined,
        }}
      />,
    )
    expect(
      screen.getByRole('button', { name: 'Answering: Revenue May to June' }),
    ).toBeInTheDocument()
    rerender(
      <DockLauncher
        askLabel="Ask something new…"
        onAsk={() => undefined}
        resume={{
          title: 'Revenue May to June',
          waiting: 'Needs your OK',
          busy: true,
          onOpen: () => undefined,
        }}
      />,
    )
    expect(screen.getByText('Needs your OK')).toBeInTheDocument()
  })
})
