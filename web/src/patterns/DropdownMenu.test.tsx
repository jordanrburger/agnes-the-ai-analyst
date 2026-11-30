import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { DropdownMenu, clickEndsMousePress } from './DropdownMenu'

function Menu() {
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger>Actions</DropdownMenu.Trigger>
      <DropdownMenu.Content>
        <DropdownMenu.Item>Rename</DropdownMenu.Item>
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

const trigger = () => screen.getByRole('button', { name: 'Actions' })
const isOpen = () => trigger().getAttribute('aria-expanded') === 'true'

describe('DropdownMenu trigger', () => {
  it('opens a touch tap when the finger lifts, not when it lands, and ignores the mouse press and click iOS sends after it', () => {
    render(<Menu />)
    fireEvent.pointerDown(trigger(), { pointerType: 'touch', pointerId: 7, button: 0 })
    expect(isOpen()).toBe(false)
    fireEvent.pointerUp(trigger(), { pointerType: 'touch', pointerId: 7, button: 0 })
    expect(isOpen()).toBe(true)
    expect(fireEvent.mouseDown(trigger(), { button: 0 })).toBe(false)
    fireEvent.click(trigger(), { detail: 1 })
    expect(isOpen()).toBe(true)
  })

  it('opens a touch tap on the click when the release never reaches the trigger', () => {
    render(<Menu />)
    fireEvent.pointerDown(trigger(), { pointerType: 'touch', pointerId: 7, button: 0 })
    fireEvent.pointerCancel(trigger(), { pointerType: 'touch', pointerId: 7 })
    expect(isOpen()).toBe(false)
    fireEvent.click(trigger(), { detail: 1 })
    expect(isOpen()).toBe(true)
  })

  it('opens on a tap that sends a click with no pointer events', () => {
    render(<Menu />)
    fireEvent.click(trigger(), { detail: 1 })
    expect(isOpen()).toBe(true)
  })

  it('opens on a mouse click and lists its items', async () => {
    render(<Menu />)
    await userEvent.click(trigger())
    expect(isOpen()).toBe(true)
    expect(await screen.findByRole('menuitem', { name: 'Rename' })).toBeInTheDocument()
  })

  it('treats a click as the end of a mouse press only for a mouse, within five seconds', () => {
    expect(clickEndsMousePress('mouse', 100, 200)).toBe(true)
    expect(clickEndsMousePress(undefined, 100, 200)).toBe(true)
    expect(clickEndsMousePress('touch', 100, 200)).toBe(false)
    expect(clickEndsMousePress('mouse', null, 200)).toBe(false)
    expect(clickEndsMousePress('mouse', 100, 5200)).toBe(false)
  })
})
