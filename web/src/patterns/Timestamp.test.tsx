import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Timestamp } from './Timestamp'
import { formatAbsolute, formatTimestamp, parseTimestamp } from './timeFormat'

const now = new Date('2026-10-14T12:00:00Z')
const originalZone = process.env.TZ

async function exactIn(zone: string, value: string) {
  process.env.TZ = zone
  vi.resetModules()
  const { formatExact } = await import('./timeFormat')
  return formatExact(value).split(' (')
}

describe('Timestamp', () => {
  it('shows a recent time relative', () => {
    render(<Timestamp value="2026-10-14 11:00" now={now} />)
    expect(screen.getByText(formatTimestamp('2026-10-14 11:00', { now }))).toBeInTheDocument()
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

  describe('exact time on hover', () => {
    afterEach(() => {
      if (originalZone === undefined) delete process.env.TZ
      else process.env.TZ = originalZone
    })

    it('names the local zone, adds UTC once, and drops the seconds', async () => {
      const [local, utc] = await exactIn('Europe/Prague', '2026-10-15T10:46:22Z')
      expect(local).toMatch(/12:46/)
      expect(utc).toMatch(/^10:46.*UTC\)$/)
      expect(`${local}${utc}`).not.toMatch(/:22/)
    })

    it('gives the UTC day when it differs from the local one', async () => {
      const [local, utc] = await exactIn('Europe/Prague', '2026-10-15T23:30:00Z')
      expect(local).toMatch(/16/)
      expect(utc).toMatch(/15\D.*(23|11):30.*UTC\)$/)
    })

    it('shows the time once when the local zone is UTC', async () => {
      const [local, utc] = await exactIn('UTC', '2026-10-15T10:46:22Z')
      expect(utc).toBeUndefined()
      expect(local?.match(/10:46/g)).toHaveLength(1)
    })
  })
})

describe('Timestamp inside a row', () => {
  it('keeps the exact time as a title without adding a tab stop', () => {
    render(<Timestamp value="2026-10-21T09:00:00Z" mode="relative" focusable={false} />)
    const time = document.querySelector('time')!
    expect(time.getAttribute('tabindex')).toBeNull()
    expect(time.getAttribute('title')).toBeTruthy()
  })
})
