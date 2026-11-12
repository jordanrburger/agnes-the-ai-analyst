import { describe, expect, it } from 'vitest'
import type { DayItem } from './dayModel'
import { mergeMoved, movedOrder, urgentSections } from './urgent'

const now = new Date('2026-10-22T09:00:00')
const source = { id: 'x', name: 'X' }
const action = { label: 'Open', href: '/x' }

const meeting = (title: string, start: string): DayItem => ({
  kind: 'meeting',
  id: title,
  title,
  start,
  action,
  source,
})

const agent = (title: string, failed: boolean, urgent: boolean): DayItem =>
  ({
    kind: 'agent',
    id: title,
    title,
    at: now.toISOString(),
    urgent,
    agent: { failed } as never,
    action,
    source,
  }) as DayItem

describe('urgentSections', () => {
  it('lifts Needs you for a failed agent and Today for a meeting within 30 minutes', () => {
    const found = urgentSections({
      needs: [agent('Daily report', true, true)],
      meetings: [meeting('Standup', '2026-10-22T09:20:00')],
      now,
    })
    expect(found.map((f) => f.section)).toEqual(['needs', 'today'])
    expect(found[0]!.reason).toBe('your agent Daily report failed')
    expect(found[1]!.reason).toMatch(/^Standup starts at /)
  })

  it('leaves calm days alone', () => {
    expect(
      urgentSections({
        needs: [agent('Digest', false, false)],
        meetings: [meeting('Later', '2026-10-22T11:00:00'), meeting('Past', '2026-10-22T08:00:00')],
        now,
      }),
    ).toEqual([])
  })

  it('keeps Today up while a meeting runs and ignores all-day events', () => {
    const running = urgentSections({
      needs: [],
      meetings: [
        { ...meeting('Offsite', '2026-10-22T00:00:00'), allDay: true } as DayItem,
        { ...meeting('Review', '2026-10-22T08:45:00'), end: '2026-10-22T09:30:00' } as DayItem,
      ],
      now,
    })
    expect(running).toEqual([{ section: 'today', reason: 'Review is on now' }])
  })

  it('names a blocked agent', () => {
    const [found] = urgentSections({ needs: [agent('Sync', false, true)], meetings: [], now })
    expect(found).toEqual({ section: 'needs', reason: 'your agent Sync is blocked' })
  })
})

describe('movedOrder', () => {
  it('puts moved sections first and keeps the rest in the person’s order', () => {
    expect(
      movedOrder(['numbers', 'today', 'needs', 'pickup'], [{ section: 'needs', reason: '' }]),
    ).toEqual(['needs', 'numbers', 'today', 'pickup'])
  })

  it('keeps what moved earlier in the day', () => {
    const known = [{ section: 'needs' as const, reason: 'A failed' }]
    expect(mergeMoved(known, [])).toBe(known)
    expect(mergeMoved(known, [{ section: 'today', reason: 'B' }])).toHaveLength(2)
  })
})
