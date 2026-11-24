import { describe, expect, it } from 'vitest'
import type { HomePin } from './api'
import type { DayItem } from './dayModel'
import { dayLine, untilText } from './dayLine'

const NOW = new Date('2026-10-22T09:10:00')

const source = { id: 's', name: 'S' }
const action = { label: 'Open', href: '#' }

const meeting = (id: string, start: string, end: string, title: string): DayItem => ({
  kind: 'meeting',
  id,
  start: new Date(start).toISOString(),
  end: new Date(end).toISOString(),
  title,
  action,
  source,
})

const task = (id: string, due: string): DayItem => ({
  kind: 'task',
  id,
  status: 'todo',
  stage: 'todo',
  due: new Date(due).toISOString(),
  title: id,
  action,
  source,
})

const pin = (id: string, label: string, row: unknown[]): HomePin =>
  ({
    id,
    artifact_id: 'a',
    query_name: id,
    query_description: label,
    position: 0,
    available: true,
    last_value: {
      name: id,
      mode: 'viewer',
      columns: ['value', 'previous', 'good'],
      rows: [row],
      row_count: 1,
      truncated: false,
    },
  }) as HomePin

describe('today in one line', () => {
  it('says what needs you, the next meeting and the worst-moving number, each a link', () => {
    const facts = dayLine({
      needs: 3,
      meetings: [
        meeting('m0', '2026-10-22T08:00:00', '2026-10-22T08:30:00', 'Earlier sync'),
        meeting('m1', '2026-10-22T09:30:00', '2026-10-22T10:00:00', 'October close stand-up'),
      ],
      pins: [
        pin('p1', 'Pipeline', [130, 100, 'up']),
        pin('p2', 'Overdue receivables', [115, 100, 'down']),
      ],
      tasks: [task('t1', '2026-10-21T17:00:00')],
      now: NOW,
    })
    expect(facts.map((f) => [f.text, f.href])).toEqual([
      ['3 things need you', '#home-needs-you'],
      ['October close stand-up in 20 min', '#home-today'],
      ['overdue receivables up 15%', '#home-numbers'],
    ])
  })

  it('names a small count that moved in units, the same way its card does', () => {
    const facts = dayLine({ pins: [pin('p1', 'Churned accounts', [4, 3, 'down'])], now: NOW })
    expect(facts.map((f) => f.text)).toEqual(['churned accounts up 1'])
  })

  it('falls back to the best good move and counts overdue tasks', () => {
    const facts = dayLine({
      needs: 0,
      meetings: [meeting('m', '2026-10-22T15:00:00', '2026-10-22T16:00:00', 'Too far off')],
      pins: [pin('p1', 'Pipeline', [130, 100, 'up'])],
      tasks: [task('t1', '2026-10-20T17:00:00'), task('t2', '2026-10-21T17:00:00')],
      now: NOW,
    })
    expect(facts.map((f) => f.text)).toEqual(['pipeline up 30%', '2 overdue tasks'])
  })

  it('names the next meeting, not the all-day event around it', () => {
    const offsite = {
      ...meeting('a', '2026-10-22T00:00:00', '2026-10-23T00:00:00', 'Planning week'),
      allDay: true,
    } as DayItem
    const facts = dayLine({
      meetings: [offsite, meeting('m', '2026-10-22T09:30:00', '2026-10-22T10:00:00', 'Sync')],
      now: NOW,
    })
    expect(facts.map((f) => f.text)).toEqual(['Sync in 20 min'])
  })

  it('says a meeting is on now and stays empty when there is nothing to say', () => {
    const on = dayLine({
      meetings: [meeting('m', '2026-10-22T09:00:00', '2026-10-22T09:30:00', 'Stand-up')],
      now: NOW,
    })
    expect(on.map((f) => f.text)).toEqual(['Stand-up is on now'])
    expect(dayLine({ needs: 0, meetings: [], pins: [], tasks: [], now: NOW })).toEqual([])
    expect(dayLine({ pins: [pin('p', 'Flat', [100, 100, 'up'])], now: NOW })).toEqual([])
  })

  it.each([
    { minutes: 20, expected: 'in 20 min' },
    { minutes: 90, expected: 'in 1 h 30 min' },
    { minutes: 121, expected: 'in 2 h' },
  ])('writes a $minutes min wait as $expected', ({ minutes, expected }) => {
    expect(untilText(minutes * 60_000)).toBe(expected)
  })
})
