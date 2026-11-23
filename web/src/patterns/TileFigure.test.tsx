import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { TileFigure, periodLabel, periodName, rangeOf } from './TileFigure'

describe('TileFigure', () => {
  it('names periods briefly under the chart and in full in the hover card', () => {
    expect(periodLabel('2026-07')).toBe('Jul')
    expect(periodName('2026-07')).toBe('Jul 2026')
    expect(periodName('2026-W34')).toBe('Week 34, 2026')
  })

  it('shows the date and value of the point under the pointer', () => {
    const { container } = render(
      <TileFigure
        data={{
          shape: 'trend',
          values: [10, 20, 30],
          periods: ['2026-09', '2026-10', '2026-11'],
          display: ['$10', '$20', '$30'],
        }}
      />,
    )
    const plot = container.querySelector('.tile-figure__plot')!
    plot.getBoundingClientRect = () => ({ left: 0, width: 200 }) as DOMRect
    fireEvent.pointerMove(plot, { clientX: 0 })
    expect(screen.getByText('Sep 2026')).toBeInTheDocument()
    expect(screen.getByText('$10')).toBeInTheDocument()
    fireEvent.pointerLeave(plot)
    expect(screen.queryByText('Sep 2026')).toBeNull()
  })

  it('draws progress to the goal when a number has no history yet', () => {
    render(
      <TileFigure
        data={{ shape: 'goal', values: [90], target: 100, goalText: '90% of 100 goal' }}
      />,
    )
    expect(screen.getByRole('meter', { name: '90% of 100 goal' })).toHaveAttribute(
      'aria-valuenow',
      '90',
    )
  })
})

describe('Range of earlier periods', () => {
  it('spans the six periods before the latest one', () => {
    expect(rangeOf([9, 6, 5, 6, 4, 5, 3, 2, 3, 2, 3, 3, 4])).toEqual({
      low: 2,
      high: 3,
      periods: 6,
    })
  })

  it('needs at least three earlier periods', () => {
    expect(rangeOf([5, 6, 7])).toBeNull()
    expect(rangeOf([5, 6, 7, 8])).toEqual({ low: 5, high: 7, periods: 3 })
  })
})
