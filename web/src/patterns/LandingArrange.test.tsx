import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { LandingArrange, LandingArrangeMenu } from './LandingArrange'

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

  it('hides a section with its eye and renders no chips row', async () => {
    const onHide = vi.fn()
    render(
      <LandingArrange
        label="Sections"
        items={items}
        editing
        hidden={[{ key: 'd', label: 'Tasks' }]}
        onHide={onHide}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Hide Today' }))
    expect(onHide).toHaveBeenCalledWith('b')
    expect(screen.queryByRole('group', { name: 'Hidden sections' })).toBeNull()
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

  it('moves focus to Add section after hiding and to the grip when a section comes back', async () => {
    function Harness() {
      const [hidden, setHidden] = useState<string[]>([])
      return (
        <>
          <LandingArrangeMenu
            add
            keepFocus
            label="Add section"
            heading="Hidden sections"
            empty="All sections are on Home"
            icon={null}
            count={hidden.length}
            options={items
              .filter((item) => hidden.includes(item.key))
              .map((item) => ({ key: item.key, label: item.label, description: 'A line' }))}
            onSelect={(key) => setHidden((now) => now.filter((k) => k !== key))}
          />
          <LandingArrange
            label="Sections"
            items={items.filter((item) => !hidden.includes(item.key))}
            editing
            hidden={items.filter((item) => hidden.includes(item.key))}
            onHide={(key) => setHidden((now) => [...now, key])}
          />
        </>
      )
    }
    render(<Harness />)
    await userEvent.click(screen.getByRole('button', { name: 'Hide Today' }))
    expect(screen.getByRole('button', { name: 'Add section, 1' })).toHaveFocus()
    expect(screen.getByText('Today hidden · Add it back from + Add section')).toBeInTheDocument()
    await userEvent.keyboard('{Enter}')
    await userEvent.click(await screen.findByRole('menuitem', { name: /Today/ }))
    expect(screen.getByRole('button', { name: 'Move Today' })).toHaveFocus()
    expect(screen.getByText('Today shown')).toBeInTheDocument()
  })

  it('says when every section is already on the page', async () => {
    render(
      <LandingArrangeMenu
        label="Add section"
        heading="Hidden sections"
        empty="All sections are on Home"
        icon={null}
        options={[]}
        onSelect={vi.fn()}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Add section' }))
    expect(await screen.findByText('All sections are on Home')).toBeInTheDocument()
  })

  it('marks the current option', async () => {
    render(
      <LandingArrangeMenu
        label="Layouts"
        heading="Start from a layout"
        icon={null}
        options={[
          { key: 'day', label: 'My day', description: 'Day first', current: true },
          { key: 'inbox', label: 'Inbox zero', description: 'Inbox first' },
        ]}
        onSelect={vi.fn()}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Layouts' }))
    expect(await screen.findByRole('menuitem', { name: /My day/ })).toHaveAttribute(
      'aria-current',
      'true',
    )
  })
})
