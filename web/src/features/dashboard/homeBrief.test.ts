import { describe, expect, it } from 'vitest'
import { briefFacts } from './HomeBrief'

const ids = (facts: { id: string }[]) => facts.map((fact) => fact.id)
const base = { flagged: [], tracked: 0, upNext: 0, calm: true, pinned: 3 }

describe('Home brief', () => {
  it('leads with numbers, then what is up next, then the next meeting', () => {
    expect(
      ids(
        briefFacts({
          ...base,
          flagged: ['Churned accounts'],
          upNext: 4,
          meeting: { title: 'Pipeline review', at: '10:00' },
        }),
      ),
    ).toEqual(['numbers', 'up-next', 'meeting'])
  })

  it('welcomes a first visit only when nothing is pinned and nothing is up next', () => {
    expect(ids(briefFacts({ ...base, pinned: 0 }))).toEqual(['welcome'])
    expect(ids(briefFacts({ ...base, pinned: 0, upNext: 2 }))).toEqual(['up-next'])
  })
})
