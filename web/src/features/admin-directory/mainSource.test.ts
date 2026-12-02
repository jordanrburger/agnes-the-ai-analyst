import { describe, expect, it } from 'vitest'
import { mainSourceSummary, type MainSourceGroup, type MainSourcePlanOut } from './mainSource'

const group = (count = 0): MainSourceGroup => ({ count, sample: [] })

const plan = (counts: {
  leaving?: number
  edited_leaving?: number
  returning?: number
  departures?: number
  primary_emails?: number
}): MainSourcePlanOut => ({
  plan_id: 'p1',
  source: 'hr',
  current: null,
  leaving: group(counts.leaving),
  edited_leaving: group(counts.edited_leaving),
  returning: group(counts.returning),
  departures: group(counts.departures),
  primary_emails: group(counts.primary_emails),
})

describe('mainSourceSummary', () => {
  it('says how many people leave, come back, change departure and change email', () => {
    expect(
      mainSourceSummary(plan({ leaving: 2, edited_leaving: 1, departures: 1, primary_emails: 3 })),
    ).toEqual([
      '2 people held only by Okta, Google or Microsoft leave the directory.',
      '1 person with an admin edit leaves too; add them to the directory from Review if they belong.',
      '1 person’s departure changes.',
      '3 people get a new primary email the next time the main source sends them.',
    ])
  })

  it('says nothing for an empty group', () => {
    expect(mainSourceSummary(plan({ returning: 1 }))).toEqual([
      '1 person comes back to the directory.',
    ])
  })
})
