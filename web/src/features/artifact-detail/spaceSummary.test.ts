import { describe, expect, it } from 'vitest'
import { spaceSummary } from './spaceSummary'

const listing = (titles: string[], locked = 0) => ({
  data: titles.map((title, i) => ({ id: `s${i}`, title })),
  locked_count: locked,
})

describe('spaceSummary', () => {
  it('names the spaces that hold the artifact, counting ones the viewer cannot open', () => {
    const none = spaceSummary(listing([]), null)
    const two = spaceSummary(listing(['Sales', 'Q4']), null)
    expect(two).not.toBe(none)
    expect(two).toContain('Sales')
    expect(two).toContain('Q4')
    const hidden = spaceSummary(listing(['Sales'], 1), null)
    expect(hidden).toContain('Sales')
    expect(hidden).toMatch(/2 spaces/)
  })

  it('says the artifact is a space and how much it holds', () => {
    const space = spaceSummary(listing([]), listing(['a', 'b', 'c', 'd', 'e']))
    expect(space).not.toBe(spaceSummary(listing([]), null))
    expect(space).toMatch(/5 artifacts/)
  })
})
