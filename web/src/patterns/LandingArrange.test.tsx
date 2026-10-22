import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { LandingArrange } from './LandingArrange'

const items = [
  { key: 'a', label: 'Needs you', width: 'half' as const, node: <p>A</p> },
  { key: 'b', label: 'Today', width: 'half' as const, node: <p>B</p> },
  { key: 'c', label: 'Recent artifacts', width: 'full' as const, node: <p>C</p> },
]

describe('LandingArrange', () => {
  it('shows no handles outside arranging', () => {
    render(<LandingArrange label="Sections" items={items} onReorder={vi.fn()} />)
    expect(screen.queryByRole('button', { name: 'Move Today' })).toBeNull()
  })

  it('moves a section with the arrow keys and sets its width', async () => {
    const onReorder = vi.fn()
    const onWidth = vi.fn()
    render(
      <LandingArrange
        label="Sections"
        items={items}
        editing
        onReorder={onReorder}
        onWidth={onWidth}
      />,
    )
    screen.getByRole('button', { name: 'Move Needs you' }).focus()
    await userEvent.keyboard('{ArrowDown}')
    expect(onReorder).toHaveBeenCalledWith(['b', 'a', 'c'])
    await userEvent.click(screen.getAllByRole('radio', { name: 'Full' })[0]!)
    expect(onWidth).toHaveBeenCalledWith('a', 'full')
  })

  it('lets a lone half fill its row and says so while arranging', () => {
    const { container } = render(
      <LandingArrange label="Sections" items={[items[0]!, items[2]!]} editing onWidth={vi.fn()} />,
    )
    expect(container.querySelector('[data-span="alone"]')).not.toBeNull()
    expect(screen.getByText('Fills the row until another half joins')).toBeInTheDocument()
    expect(screen.getAllByRole('radio', { name: 'Half' })[0]).toBeChecked()
  })

  it('hides a section with its eye and shows hidden ones as chips', async () => {
    const onHide = vi.fn()
    const onShow = vi.fn()
    render(
      <LandingArrange
        label="Sections"
        items={items}
        editing
        hidden={[{ key: 'd', label: 'Tasks' }]}
        onHide={onHide}
        onShow={onShow}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Hide Today' }))
    expect(onHide).toHaveBeenCalledWith('b')
    await userEvent.click(screen.getByRole('button', { name: 'Show Tasks' }))
    expect(onShow).toHaveBeenCalledWith('d')
  })

  it('announces a keyboard move and says when a section is already first', async () => {
    render(<LandingArrange label="Sections" items={items} editing onReorder={vi.fn()} />)
    screen.getByRole('button', { name: 'Move Today' }).focus()
    await userEvent.keyboard('{ArrowUp}')
    expect(screen.getByText('Today moved to 1 of 3')).toBeInTheDocument()
    screen.getByRole('button', { name: 'Move Needs you' }).focus()
    await userEvent.keyboard('{ArrowUp}')
    expect(screen.getByText('Needs you is already first')).toBeInTheDocument()
  })

  it('keeps focus on the matching chip after hiding and on the grip after showing', async () => {
    function Harness() {
      const [hidden, setHidden] = useState<string[]>([])
      return (
        <LandingArrange
          label="Sections"
          items={items.filter((item) => !hidden.includes(item.key))}
          editing
          hidden={items.filter((item) => hidden.includes(item.key))}
          onHide={(key) => setHidden((now) => [...now, key])}
          onShow={(key) => setHidden((now) => now.filter((k) => k !== key))}
        />
      )
    }
    render(<Harness />)
    await userEvent.click(screen.getByRole('button', { name: 'Hide Today' }))
    expect(screen.getByRole('button', { name: 'Show Today' })).toHaveFocus()
    expect(screen.getByText('Today hidden')).toBeInTheDocument()
    await userEvent.keyboard('{Enter}')
    expect(screen.getByRole('button', { name: 'Move Today' })).toHaveFocus()
    expect(screen.getByText('Today shown')).toBeInTheDocument()
  })
})
