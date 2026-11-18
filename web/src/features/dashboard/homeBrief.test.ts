import { describe, expect, it } from 'vitest'
import { briefFacts, standCounts } from './HomeBrief'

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

describe('Where you stand counts', () => {
  const pin = (id: string, value: number, target: number) =>
    ({
      id,
      available: true,
      last_value: {
        columns: ['period', 'value', 'target', 'good'],
        rows: [
          ['2026-10', value - 1, target, 'up'],
          ['2026-11', value, target, 'up'],
        ],
      },
    }) as never

  it('counts each number once: attention first, then on, close to or off target', () => {
    const pins = [pin('a', 98, 100), pin('b', 105, 100), pin('c', 50, 100), pin('d', 80, 100)]
    expect(standCounts(pins, (p: { id: string }) => p.id === 'c')).toEqual({
      attention: 1,
      onTarget: 1,
      closeToTarget: 1,
      offTarget: 1,
    })
  })

  it('leaves the needs fact unlinked when the section is hidden', () => {
    const facts = briefFacts({ ...base, needs: 3, linked: false })
    expect(facts.find((fact) => fact.id === 'needs')?.href).toBeUndefined()
  })
})
