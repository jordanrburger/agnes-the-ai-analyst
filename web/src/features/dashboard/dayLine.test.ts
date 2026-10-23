import { describe, expect, it } from 'vitest'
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
  due: new Date(due).toISOString(),
  title: id,
  action,
  source,
})

describe('today in one line', () => {
  it('says what needs you, the next meeting and overdue tasks, each a link', () => {
    const facts = dayLine({
      needs: 3,
      meetings: [
        meeting('m0', '2026-10-22T08:00:00', '2026-10-22T08:30:00', 'Earlier sync'),
        meeting('m1', '2026-10-22T09:30:00', '2026-10-22T10:00:00', 'October close stand-up'),
      ],
      tasks: [task('t1', '2026-10-21T17:00:00')],
      now: NOW,
    })
    expect(facts.map((f) => [f.text, f.href])).toEqual([
      ['3 things need you', '#home-needs-you'],
      ['October close stand-up in 20 min', '#home-today'],
      ['1 overdue task', '#home-tasks'],
    ])
  })

  it('counts overdue tasks and skips a meeting that is too far off', () => {
    const facts = dayLine({
      needs: 0,
      meetings: [meeting('m', '2026-10-22T15:00:00', '2026-10-22T16:00:00', 'Too far off')],
      tasks: [task('t1', '2026-10-20T17:00:00'), task('t2', '2026-10-21T17:00:00')],
      now: NOW,
    })
    expect(facts.map((f) => f.text)).toEqual(['2 overdue tasks'])
  })

  it('says a meeting is on now and stays empty when there is nothing to say', () => {
    const on = dayLine({
      meetings: [meeting('m', '2026-10-22T09:00:00', '2026-10-22T09:30:00', 'Stand-up')],
      now: NOW,
    })
    expect(on.map((f) => f.text)).toEqual(['Stand-up is on now'])
    expect(dayLine({ needs: 0, meetings: [], tasks: [], now: NOW })).toEqual([])
  })

  it.each([
    { minutes: 20, expected: 'in 20 min' },
    { minutes: 90, expected: 'in 1 h 30 min' },
    { minutes: 121, expected: 'in 2 h' },
  ])('writes a $minutes min wait as $expected', ({ minutes, expected }) => {
    expect(untilText(minutes * 60_000)).toBe(expected)
  })
})
