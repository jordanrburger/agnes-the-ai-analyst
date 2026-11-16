import { describe, expect, it } from 'vitest'
import { briefFacts } from './HomeBrief'

const text = (facts: { text: string }[]) => facts.map((fact) => fact.text)

describe('Home brief', () => {
  it('names one number, counts several, and adds what is up next', () => {
    expect(
      text(
        briefFacts({ flagged: ['Churned accounts'], tracked: 7, upNext: 4, calm: true, pinned: 7 }),
      ),
    ).toEqual(['Churned accounts needs attention', '4 things are up next'])
    expect(
      text(briefFacts({ flagged: ['A', 'B'], tracked: 7, upNext: 1, calm: true, pinned: 7 })),
    ).toEqual(['2 numbers need attention', '1 thing is up next'])
  })

  it('says numbers look normal and nothing needs you on a calm day', () => {
    expect(text(briefFacts({ flagged: [], tracked: 3, upNext: 0, calm: true, pinned: 3 }))).toEqual(
      ['your 3 numbers look normal', 'nothing needs you right now'],
    )
  })

  it('welcomes a first visit with nothing pinned and nothing up next', () => {
    expect(
      briefFacts({ flagged: [], tracked: 0, upNext: 0, calm: true, pinned: 0 }).map((f) => f.id),
    ).toEqual(['welcome'])
  })
})
