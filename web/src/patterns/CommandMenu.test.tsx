import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { CommandMenu, nextCommand, type CommandMenuItem } from './CommandMenu'

const items: CommandMenuItem[] = [
  { id: 'h1', label: 'Heading 1', group: 'Text', hint: '#' },
  { id: 'table', label: 'Table', group: 'Insert', disabledReason: 'Not inside a list.' },
  { id: 'image', label: 'Image', group: 'Insert' },
]

describe('CommandMenu', () => {
  it('groups the commands, shows hints and why an item is off, and picks on click', () => {
    const onPick = vi.fn()
    render(
      <CommandMenu
        label="Insert a block"
        items={items}
        active="h1"
        onActive={vi.fn()}
        onPick={onPick}
        anchor={{ left: 10, top: 10, bottom: 30 }}
        emptyText="Nothing matches."
      />,
    )
    expect(screen.getByText('Text')).toBeInTheDocument()
    expect(screen.getByText('Insert')).toBeInTheDocument()
    expect(screen.getByText('#')).toBeInTheDocument()
    expect(screen.getByText('Not inside a list.')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Image'))
    expect(onPick).toHaveBeenCalledWith('image')
  })

  it('says so when nothing matches', () => {
    render(
      <CommandMenu
        label="Insert a block"
        items={[]}
        active={null}
        onActive={vi.fn()}
        onPick={vi.fn()}
        anchor={{ left: 10, top: 10, bottom: 30 }}
        emptyText="Nothing matches."
      />,
    )
    expect(screen.getByText('Nothing matches.')).toBeInTheDocument()
  })

  it('steps over disabled items and wraps around', () => {
    expect(nextCommand(items, 'h1', 1)).toBe('image')
    expect(nextCommand(items, 'image', 1)).toBe('h1')
    expect(nextCommand(items, 'h1', -1)).toBe('image')
    expect(nextCommand(items, null, 1)).toBe('h1')
    expect(nextCommand([], null, 1)).toBeNull()
  })
})
