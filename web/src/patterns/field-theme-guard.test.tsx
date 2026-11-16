import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { Select, TextInput } from '@keboola/design'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

const SHELL =
  '[class~="tw:bg-muted"][class~="tw:border-solid"]:is([class~="tw:border-input"], [class~="tw:border-destructive"], [class~="tw:border-warning-500"])'
const START_ADDON = '[class~="tw:[&:not(:empty)]:pl-4"]'
const END_ADDON = '[class~="tw:[&:not(:empty)]:pr-4"]'
const LOOK_NEXT = readFileSync(
  join(__dirname, '..', '..', '..', 'app', 'web', 'static', 'css', 'look-next.css'),
  'utf8',
)

describe('field theme hooks in look-next.css', () => {
  it('the stylesheet still themes the shell and its addons', () => {
    expect(LOOK_NEXT).toContain(SHELL)
    expect(LOOK_NEXT).toContain(START_ADDON)
    expect(LOOK_NEXT).toContain(END_ADDON)
    expect(LOOK_NEXT).toContain('[class~="tw:border-warning-500"]')
    expect(LOOK_NEXT).toContain('[class~="tw:border-destructive"]')
  })

  it('a TextInput renders the shell, a start addon and its state classes', () => {
    const { rerender } = render(
      <TextInput aria-label="Name" prefix={<span>@</span>} allowClear value="x" />,
    )
    const shell = screen.getByLabelText('Name').closest(SHELL)
    expect(shell).not.toBeNull()
    expect(shell?.querySelector(START_ADDON)).not.toBeNull()
    expect(shell?.querySelector(END_ADDON)).not.toBeNull()
    rerender(<TextInput aria-label="Name" state="warning" />)
    expect(screen.getByLabelText('Name').closest(SHELL)).toHaveClass('tw:border-warning-500')
    rerender(<TextInput aria-label="Name" state="error" />)
    expect(screen.getByLabelText('Name').closest(SHELL)).toHaveClass('tw:border-destructive')
  })

  it('a Select trigger is the shell', () => {
    render(
      <Select
        aria-label="Kind"
        items={[{ value: 'a', label: 'A' }]}
        value="a"
        onValueChange={() => {}}
      />,
    )
    expect(screen.getByRole('combobox', { name: 'Kind' }).matches(SHELL)).toBe(true)
  })
})
