import { describe, expect, it } from 'vitest'
import { sheetLines } from './PageSheet'

describe('placeholder sheet lines', () => {
  it('draws the same lines for the same artifact', () => {
    expect(sheetLines('abc')).toEqual(sheetLines('abc'))
  })

  it('varies the lines between artifacts and ends on a short line', () => {
    const shapes = new Set(Array.from({ length: 40 }, (_, i) => sheetLines(`a${i}`).join(',')))
    expect(shapes.size).toBeGreaterThan(20)
    for (let i = 0; i < 40; i++) expect(sheetLines(`a${i}`).at(-1)).toBeLessThanOrEqual(64)
  })
})
