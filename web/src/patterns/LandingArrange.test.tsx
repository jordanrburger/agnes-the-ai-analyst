import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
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

  it('leaves room beside a lone half while arranging', () => {
    const { container } = render(
      <LandingArrange label="Sections" items={[items[0]!, items[2]!]} editing />,
    )
    expect(container.querySelector('.landing-arrange__room')).not.toBeNull()
  })
})
