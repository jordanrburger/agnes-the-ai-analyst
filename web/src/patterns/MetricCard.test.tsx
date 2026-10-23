import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { DeltaChip } from './DeltaChip'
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
