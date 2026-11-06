import { fireEvent, render, screen } from '@testing-library/react'
import { useRef } from 'react'
import { describe, expect, it } from 'vitest'
import { useRailMenu } from './useRailMenu'

function Harness() {
  const nav = useRef<HTMLElement>(null)
  const { menu } = useRailMenu(nav, '/')
  const help = menu('help')
  return (
    <nav ref={nav}>
      <button type="button" {...help.trigger}>
        Help
      </button>
      <div role="menu" {...help.panel}>
        <button type="button" role="menuitem">
          Docs
        </button>
      </div>
    </nav>
  )
}

describe('rail help menu', () => {
  it('returns focus quietly on Escape when the menu was opened with the pointer', () => {
    render(<Harness />)
    const trigger = screen.getByRole('button', { name: 'Help' })
    fireEvent.click(trigger, { detail: 1 })
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(document.activeElement).toBe(trigger)
    expect(trigger.hasAttribute('data-quiet-focus')).toBe(true)
    fireEvent.blur(trigger)
    expect(trigger.hasAttribute('data-quiet-focus')).toBe(false)
  })

  it('keeps the focus ring on Escape when the menu was opened from the keyboard', () => {
    render(<Harness />)
    const trigger = screen.getByRole('button', { name: 'Help' })
    fireEvent.click(trigger, { detail: 0 })
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(document.activeElement).toBe(trigger)
    expect(trigger.hasAttribute('data-quiet-focus')).toBe(false)
  })
})
