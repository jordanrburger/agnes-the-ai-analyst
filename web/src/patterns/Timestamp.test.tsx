import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Timestamp } from './Timestamp'
import { formatAbsolute, formatTimestamp, parseTimestamp } from './timeFormat'

const now = new Date('2026-10-14T12:00:00Z')

describe('Timestamp', () => {
  it('shows a recent time relative and keeps the exact instant on the element', () => {
    render(<Timestamp value="2026-10-14 11:00" now={now} />)
    const time = screen.getByText(formatTimestamp('2026-10-14 11:00', { now }))
    expect(time.tagName).toBe('TIME')
    expect(time).toHaveAttribute('datetime', '2026-10-14T11:00:00.000Z')
  })

  it('switches to the absolute format at seven days', () => {
    const older = '2026-10-07T11:59:00Z'
    expect(formatTimestamp(older, { now })).toBe(formatAbsolute(older))
    expect(formatTimestamp('2026-10-08T12:00:00Z', { now })).not.toBe(
      formatAbsolute('2026-10-08T12:00:00Z'),
    )
  })

  it('reads a zone-less server time as UTC and refuses garbage', () => {
    expect(parseTimestamp('2026-10-14T10:00:00')?.toISOString()).toBe('2026-10-14T10:00:00.000Z')
    expect(parseTimestamp('not a date')).toBeNull()
    render(<Timestamp value="not a date" />)
    expect(screen.getByText('—')).toBeInTheDocument()
  })
})
