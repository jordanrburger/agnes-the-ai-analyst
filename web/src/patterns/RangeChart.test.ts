import { describe, expect, it } from 'vitest'
import { rangeOf } from './RangeChart'

describe('Range of earlier periods', () => {
  it('spans the six periods before the latest one', () => {
    expect(rangeOf([9, 6, 5, 6, 4, 5, 3, 2, 3, 2, 3, 3, 4])).toEqual({
      low: 2,
      high: 3,
      periods: 6,
    })
  })

  it('needs at least three earlier periods', () => {
    expect(rangeOf([5, 6, 7])).toBeNull()
    expect(rangeOf([5, 6, 7, 8])).toEqual({ low: 5, high: 7, periods: 3 })
  })
})
