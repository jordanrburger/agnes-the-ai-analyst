import { describe, expect, it } from 'vitest'
import { clock } from '../../patterns'
import type { DayItem } from './dayModel'
import { canPrepare, meetingFact, nextToPrepare, taskFact } from './rowFacts'

type Meeting = Extract<DayItem, { kind: 'meeting' }>
type Task = Extract<DayItem, { kind: 'task' }>

const now = new Date('2026-10-23T10:00:00+02:00')
const source = { id: 'cal', name: 'Google Calendar' }
const action = { label: 'Open', href: 'https://calendar.example.com' }

const meeting = (over: Partial<Meeting> = {}): Meeting => ({
  kind: 'meeting',
  id: 'm',
  title: 'Agnes Sync',
  start: '2026-10-23T10:20:00+02:00',
  end: '2026-10-23T11:00:00+02:00',
  action,
  source,
  about: { kind: 'meeting', title: 'Agnes Sync', attendees: ['Ana'] },
  ...over,
})

const task = (over: Partial<Task> = {}): Task => ({
  kind: 'task',
  id: 't',
  title: 'Ship Home readers',
  status: 'todo',
  stage: 'todo',
  action,
  source,
  ...over,
})

describe('the one fact a row carries', () => {
  it('says how soon a meeting starts, or that it is on', () => {
    expect(meetingFact(meeting(), now)).toEqual({ label: 'Starts in 20 min', tone: 'now' })
    expect(meetingFact(meeting({ start: '2026-10-23T09:45:00+02:00' }), now)?.label).toBe('On now')
    expect(
      meetingFact(meeting({ start: '2026-10-23T13:00:00+02:00', end: undefined }), now),
    ).toBeNull()
    expect(meetingFact(meeting({ allDay: true }), now)).toBeNull()
  })

  it('puts blocked before overdue before due today before a meeting mention', () => {
    const mentions = [{ start: '2026-10-23T14:00:00+02:00' }]
    expect(taskFact(task({ status: 'blocked', due: '2026-10-01', mentions }), now)?.label).toBe(
      'Blocked',
    )
    expect(taskFact(task({ due: '2026-10-20T00:00:00', mentions }), now)?.label).toBe('Overdue')
    expect(taskFact(task({ due: '2026-10-23T00:00:00', mentions }), now)?.label).toBe('Due today')
    expect(taskFact(task({ mentions }), now)?.label).toBe(
      `In the ${clock(new Date(mentions[0]!.start))} meeting`,
    )
    expect(taskFact(task({ mentions: [{ start: '2026-10-23T08:00:00+02:00' }] }), now)).toBeNull()
  })
})

describe('Prepare', () => {
  it('skips solo, short, all-day and finished meetings', () => {
    expect(canPrepare(meeting(), now)).toBe(true)
    expect(canPrepare(meeting({ about: { kind: 'meeting', title: 'Focus' } }), now)).toBe(false)
    expect(canPrepare(meeting({ end: '2026-10-23T10:25:00+02:00' }), now)).toBe(false)
    expect(canPrepare(meeting({ allDay: true }), now)).toBe(false)
    expect(canPrepare(meeting({ end: '2026-10-23T09:59:00+02:00' }), now)).toBe(false)
  })

  it('is shown on the next meeting worth preparing for', () => {
    const solo = meeting({ id: 'solo', start: '2026-10-23T10:05:00+02:00', about: undefined })
    const later = meeting({
      id: 'later',
      start: '2026-10-23T15:00:00+02:00',
      end: '2026-10-23T15:30:00+02:00',
    })
    expect(nextToPrepare([later, solo, meeting()], now)).toBe('m')
  })
})
