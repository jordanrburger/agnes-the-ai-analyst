import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'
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
  it('opens a touch tap when the finger lifts, not when it lands', () => {
    render(<Menu />)
    fireEvent.pointerDown(trigger(), { pointerType: 'touch', button: 0 })
    expect(isOpen()).toBe(false)
    fireEvent.click(trigger(), { detail: 1 })
    expect(isOpen()).toBe(true)
  })

  it('opens on a tap that sends a click with no pointer events', () => {
    render(<Menu />)
    fireEvent.click(trigger(), { detail: 1 })
    expect(isOpen()).toBe(true)
  })

  it('keeps a mouse click open and a second click closes it', async () => {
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

const SRC = join(__dirname, '..')

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return name === 'api' ? [] : sources(path)
    return /\.tsx?$/.test(name) && !/\.(test|stories)\./.test(name) ? [path] : []
  })
}

describe('DropdownMenu imports', () => {
  it('come from the patterns, so every trigger opens a touch tap on release', () => {
    const own = join(__dirname, 'DropdownMenu.tsx')
    const offenders = sources(SRC).filter(
      (path) =>
        path !== own &&
        /import\s*\{[^}]*\bDropdownMenu\b[^}]*\}\s*from\s*'@keboola\/design'/.test(
          readFileSync(path, 'utf8'),
        ),
    )
    expect(
      offenders,
      "Import DropdownMenu from web/src/patterns/DropdownMenu: the design system's trigger opens on a touch press, which iPhone Safari closes again on release.",
    ).toEqual([])
  })
})
