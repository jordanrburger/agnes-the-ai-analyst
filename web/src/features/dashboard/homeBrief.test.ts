import { describe, expect, it } from 'vitest'
import { briefFacts } from './HomeBrief'

const ids = (facts: { id: string }[]) => facts.map((fact) => fact.id)
const base = { flagged: [], tracked: 0, needs: 0, calm: true, pinned: 3 }

describe('Home brief', () => {
  it('leads with numbers, then what needs you, then the next meeting', () => {
    expect(
      ids(
        briefFacts({
          ...base,
          flagged: ['Churned accounts'],
          needs: 4,
          meeting: { title: 'Pipeline review', at: '10:00' },
        }),
      ),
    ).toEqual(['numbers', 'needs', 'meeting'])
  })

  it('welcomes a first visit only when nothing is pinned and nothing needs you', () => {
    expect(ids(briefFacts({ ...base, pinned: 0 }))).toEqual(['welcome'])
    expect(ids(briefFacts({ ...base, pinned: 0, needs: 2 }))).toEqual(['needs'])
  })
})
