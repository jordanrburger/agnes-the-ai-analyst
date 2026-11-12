import { describe, expect, it } from 'vitest'
import { formatTimestamp } from '../../patterns/timeFormat'
import { dayChip } from './dayContext'

describe('day context chip', () => {
  it('names an issue by its key and links only an https url', () => {
    expect(
      dayChip({ kind: 'issue', key: 'A-1', title: 'Fix it', url: 'https://tracker.example/A-1' }),
    ).toEqual({ kind: 'issue', label: 'A-1 · Fix it', url: 'https://tracker.example/A-1' })
    expect(
      dayChip({ kind: 'issue', title: 'Fix it', url: 'http://tracker.example' }).url,
    ).toBeNull()
  })

  it('adds the start time of a timed meeting but not of an all-day one', () => {
    const start = '2026-03-02T14:30:00Z'
    const timed = dayChip({ kind: 'meeting', title: 'Sync', start })
    expect(timed.label).toBe(`Sync · ${formatTimestamp(start, { mode: 'absolute' })}`)
    expect(dayChip({ kind: 'meeting', title: 'Sync', start, all_day: true }).label).toBe('Sync')
  })
})
