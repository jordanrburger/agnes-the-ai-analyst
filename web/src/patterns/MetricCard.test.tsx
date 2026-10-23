import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { DeltaChip } from './DeltaChip'
import { Sparkline } from './Sparkline'

describe('DeltaChip', () => {
  it('shows the short form and keeps the full sentence for screen readers and the tooltip', () => {
    render(<DeltaChip movement="up" tone="good" text="8.1% vs last week" short="+8.1%" />)
    expect(screen.getByText('+8.1%')).toHaveAttribute('aria-hidden', 'true')
    expect(screen.getByText('8.1% vs last week, better than before')).toHaveClass('tw:sr-only')
    expect(screen.getByText('+8.1%').parentElement).toHaveAttribute('title', '8.1% vs last week')
  })
})

describe('Sparkline', () => {
  it('draws nothing from fewer than two real points', () => {
    const { container } = render(<Sparkline values={[4, Number.NaN]} />)
    expect(container.querySelector('svg')).toBeNull()
  })
})
