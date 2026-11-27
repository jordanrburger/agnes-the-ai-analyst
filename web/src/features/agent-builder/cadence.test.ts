import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { cadenceWords, clockWords, type Cadence } from '../../patterns/cadence'
import {
  cadencePreview,
  cadenceProblem,
  composeCadence,
  localLabel,
  parseCadence,
  scheduleCadenceText,
} from './cadence'

const WINTER = new Date('2026-01-15T12:00:00Z')
const base: Cadence = { kind: 'daily', n: 1, time: '09:00', days: [1], dom: 1 }
const zones = { prague: 'Europe/Prague', tokyo: 'Asia/Tokyo', utc: 'UTC' }

let saved: string | undefined
beforeEach(() => {
  saved = process.env.TZ
})
afterEach(() => {
  process.env.TZ = saved
})
const inZone = (zone: string) => {
  process.env.TZ = zone
}

describe('composeCadence with a schedule time zone', () => {
  it('writes the wall-clock time as given', () => {
    inZone(zones.prague)
    expect(composeCadence({ ...base, time: '07:30' }, true, WINTER)).toBe('daily 07:30')
    expect(composeCadence({ ...base, kind: 'weekdays' }, true, WINTER)).toBe('cron 0 9 * * 1-5')
    expect(composeCadence({ ...base, kind: 'days', days: [1, 3, 5] }, true, WINTER)).toBe(
      'cron 0 9 * * 1,3,5',
    )
    expect(composeCadence({ ...base, kind: 'monthly', dom: 15 }, true, WINTER)).toBe(
      'cron 0 9 15 * *',
    )
    expect(composeCadence({ ...base, kind: 'hourly', n: 4 }, true, WINTER)).toBe('every 4h')
  })

  it('collapses all seven days to daily and refuses no day', () => {
    expect(
      composeCadence({ ...base, kind: 'days', days: [0, 1, 2, 3, 4, 5, 6] }, true, WINTER),
    ).toBe('daily 09:00')
    expect(composeCadence({ ...base, kind: 'days', days: [] }, true, WINTER)).toBeNull()
    expect(composeCadence({ ...base, kind: 'custom' }, true, WINTER)).toBeNull()
  })

  it('clamps the hours between runs to 1–23', () => {
    expect(composeCadence({ ...base, kind: 'hourly', n: 40 }, true, WINTER)).toBe('every 23h')
    expect(composeCadence({ ...base, kind: 'hourly', n: 0 }, true, WINTER)).toBe('every 1h')
  })
})

describe('composeCadence without a time zone (UTC)', () => {
  it('converts the local time to UTC', () => {
    inZone(zones.prague)
    expect(composeCadence(base, false, WINTER)).toBe('daily 08:00')
  })

  it('shifts the days when the time crosses midnight in UTC', () => {
    inZone(zones.tokyo)
    expect(composeCadence({ ...base, kind: 'weekdays', time: '07:00' }, false, WINTER)).toBe(
      'cron 0 22 * * 0,1,2,3,4',
    )
  })

  it('refuses a monthly day that moves outside 1–28 in UTC', () => {
    inZone(zones.tokyo)
    const early = { ...base, kind: 'monthly' as const, dom: 1, time: '07:00' }
    expect(composeCadence(early, false, WINTER)).toBeNull()
    expect(cadenceProblem(early)).toMatch(/falls on another day of the month/)
  })
})

describe('parseCadence', () => {
  it('reads every editor kind back as written', () => {
    inZone(zones.prague)
    expect(parseCadence('daily 07:30', true, WINTER)).toMatchObject({
      kind: 'daily',
      time: '07:30',
    })
    expect(parseCadence('cron 0 9 * * 1-5', true, WINTER)).toMatchObject({ kind: 'weekdays' })
    expect(parseCadence('cron 15 9 * * 1,3', true, WINTER)).toMatchObject({
      kind: 'days',
      days: [1, 3],
      time: '09:15',
    })
    expect(parseCadence('cron 0 9 15 * *', true, WINTER)).toMatchObject({
      kind: 'monthly',
      dom: 15,
    })
    expect(parseCadence('every 6h', true, WINTER)).toMatchObject({ kind: 'hourly', n: 6 })
  })

  it('reads a UTC expression in local time and round-trips it', () => {
    inZone(zones.tokyo)
    const parsed = parseCadence('cron 0 22 * * 0,1,2,3,4', false, WINTER)
    expect(parsed).toMatchObject({ kind: 'weekdays', time: '07:00' })
    expect(composeCadence(parsed, false, WINTER)).toBe('cron 0 22 * * 0,1,2,3,4')
  })

  it('opens anything else as custom', () => {
    expect(parseCadence('every 30m', true, WINTER).kind).toBe('custom')
    expect(parseCadence('daily 07:00,19:00', true, WINTER).kind).toBe('custom')
    expect(parseCadence('cron */5 * * * *', true, WINTER).kind).toBe('custom')
  })

  it('opens a UTC expression that does not round-trip as custom', () => {
    inZone(zones.prague)
    expect(parseCadence('daily 07:00', false, WINTER).kind).toBe('daily')
    expect(parseCadence('cron 0 7 * * 1-5', false, WINTER).kind).toBe('weekdays')
    inZone(zones.tokyo)
    expect(parseCadence('cron 0 20 28 * *', false, WINTER).kind).toBe('custom')
  })

  it('starts an empty expression as every day at 9', () => {
    expect(parseCadence('', true, WINTER)).toMatchObject({ kind: 'daily', time: '09:00' })
  })
})

describe('cadence words', () => {
  it('says each kind the way the Jinja page did', () => {
    const at = clockWords('09:00')
    expect(cadenceWords({ ...base, kind: 'hourly', n: 1 })).toBe('Every hour')
    expect(cadenceWords({ ...base, kind: 'hourly', n: 3 })).toBe('Every 3 hours')
    expect(cadenceWords(base)).toBe(`Every day at ${at}`)
    expect(cadenceWords({ ...base, kind: 'weekdays' })).toBe(`Weekdays at ${at}`)
    expect(cadenceWords({ ...base, kind: 'days', days: [5, 1, 2] })).toBe(
      `Mondays, Tuesdays and Fridays at ${at}`,
    )
    expect(cadenceWords({ ...base, kind: 'days', days: [0, 6] })).toBe(
      `Saturdays and Sundays at ${at}`,
    )
    expect(cadenceWords({ ...base, kind: 'monthly', dom: 1 })).toBe(`Monthly on the 1st at ${at}`)
    expect(cadenceWords({ ...base, kind: 'monthly', dom: 12 })).toBe(`Monthly on the 12th at ${at}`)
    expect(cadenceWords({ ...base, kind: 'monthly', dom: 23 })).toBe(`Monthly on the 23rd at ${at}`)
  })

  it('appends the schedule time zone to a row, except for hourly', () => {
    expect(
      scheduleCadenceText({ schedule: 'daily 07:00', timezone: 'Europe/Prague' }, WINTER),
    ).toBe(`Every day at ${clockWords('07:00')} Europe/Prague`)
    expect(scheduleCadenceText({ schedule: 'every 2h', timezone: 'Europe/Prague' }, WINTER)).toBe(
      'Every 2 hours',
    )
  })

  it('falls back to the server label for a custom cadence, or nothing', () => {
    inZone(zones.utc)
    expect(
      scheduleCadenceText(
        { schedule: 'every 30m', timezone: null, schedule_label: 'Every 30 minutes' },
        WINTER,
      ),
    ).toBe('Every 30 minutes')
    expect(
      scheduleCadenceText(
        { schedule: 'cron */5 * * * *', timezone: null, schedule_label: 'cron */5 * * * *' },
        WINTER,
      ),
    ).toBe('')
  })

  it('rewrites UTC times in a server label to the reader’s clock', () => {
    inZone(zones.tokyo)
    expect(localLabel('Every day at 07:00 and 19:00 UTC', WINTER)).toBe(
      `Every day at ${clockWords('16:00')} and ${clockWords('04:00')} (next day your time)`,
    )
    expect(localLabel('Every 30 minutes', WINTER)).toBe('Every 30 minutes')
  })
})

describe('cadencePreview', () => {
  it('says the saved UTC time and warns about daylight saving', () => {
    inZone(zones.prague)
    expect(cadencePreview(base, '', 'Europe/Prague', WINTER)).toBe(
      `Every day at ${clockWords('09:00')} (Europe/Prague). Saved as 08:00 UTC. Schedules run on UTC, so after a daylight-saving change it runs an hour earlier or later on your clock. Edit it to move it back.`,
    )
  })

  it('has no warning where the zone keeps one offset', () => {
    inZone(zones.tokyo)
    expect(cadencePreview(base, '', 'Asia/Tokyo', WINTER)).toBe(
      `Every day at ${clockWords('09:00')} (Asia/Tokyo). Saved as 00:00 UTC.`,
    )
  })

  it('keeps the time across daylight saving with a schedule time zone', () => {
    expect(cadencePreview(base, 'Europe/Prague', 'Europe/Prague', WINTER)).toBe(
      `Every day at ${clockWords('09:00')} (Europe/Prague). It keeps this time after daylight-saving changes.`,
    )
  })

  it('shows the problem instead when nothing can be saved', () => {
    expect(cadencePreview({ ...base, kind: 'days', days: [] }, 'UTC', 'UTC', WINTER)).toBe(
      'Pick at least one day.',
    )
    expect(cadencePreview({ ...base, kind: 'monthly', dom: 30 }, 'UTC', 'UTC', WINTER)).toBe(
      'Pick a day from 1 to 28, so it runs every month.',
    )
  })
})
