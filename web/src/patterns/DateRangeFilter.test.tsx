import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { DateRangeFilter } from './DateRangeFilter'

function day(offset: number): string {
  const date = new Date()
  date.setDate(date.getDate() - offset)
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const dom = String(date.getDate()).padStart(2, '0')
  return `${date.getFullYear()}-${month}-${dom}`
}

describe('DateRangeFilter presets', () => {
  it('labels the trigger with a caller-supplied preset that matches the range', () => {
    render(
      <DateRangeFilter
        value={{ since: day(14), until: day(0) }}
        onChange={() => {}}
        presets={[{ label: 'Last 2 weeks', days: 14 }, { label: 'Everything' }]}
      />,
    )
    expect(screen.getByText('Last 2 weeks')).toBeInTheDocument()
  })

  it('keeps the default presets when none are given', () => {
    render(<DateRangeFilter value={{ since: day(30), until: day(0) }} onChange={() => {}} />)
    expect(screen.getByText('Last 30 days')).toBeInTheDocument()
  })
})
