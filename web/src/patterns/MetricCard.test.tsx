import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { DeltaChip } from './DeltaChip'
import { MetricCard } from './MetricCard'
import { Sparkline } from './Sparkline'

describe('DeltaChip', () => {
  it('shows the short form and tells screen readers the change was better than before', () => {
    render(<DeltaChip movement="up" tone="good" text="8.1% vs last week" short="+8.1%" />)
    expect(screen.getByText('+8.1%')).toHaveAttribute('aria-hidden', 'true')
    expect(screen.getByText(/better than before/)).toBeInTheDocument()
    expect(screen.queryByText(/on track|off track/)).toBeNull()
  })

  it('says off track for a number behind its target, without comparing with before', () => {
    render(
      <DeltaChip
        movement="down"
        tone="bad"
        text="4.0% under target"
        short="−4.0%"
        against="target"
      />,
    )
    expect(screen.getByText(/off track/)).toBeInTheDocument()
    expect(screen.queryByText(/than before/)).toBeNull()
  })
})

describe('Sparkline', () => {
  it('draws nothing from fewer than two real points', () => {
    const { container } = render(<Sparkline values={[4, Number.NaN]} />)
    expect(container.querySelector('svg')).toBeNull()
  })
})

describe('MetricCard', () => {
  it('opens from anywhere on a whole card, but not from its own buttons', () => {
    const onOpen = vi.fn()
    const onMenu = vi.fn()
    render(
      <MetricCard
        label="Monthly recurring revenue"
        value="$1.74M"
        onOpen={onOpen}
        whole
        figure={<div>chart</div>}
        actions={
          <button type="button" onClick={onMenu}>
            More
          </button>
        }
      />,
    )
    fireEvent.click(screen.getByText('chart'))
    expect(onOpen).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: 'Monthly recurring revenue' })).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: 'More' }))
    expect(onMenu).toHaveBeenCalledTimes(1)
    expect(onOpen).toHaveBeenCalledTimes(1)
  })

  it('leaves the card body inert unless asked', () => {
    const onOpen = vi.fn()
    render(<MetricCard label="New trials" value="87" onOpen={onOpen} figure={<div>chart</div>} />)
    fireEvent.click(screen.getByText('chart'))
    expect(onOpen).not.toHaveBeenCalled()
  })
})
