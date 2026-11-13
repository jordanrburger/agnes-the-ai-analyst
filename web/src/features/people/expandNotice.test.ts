import { describe, expect, it } from 'vitest'
import { expandNotice } from './expandNotice'

describe('expandNotice', () => {
  it('says how many of the whole company are shown and why it stopped', () => {
    expect(expandNotice(183, 1261, false)).toBe(
      'Showing 183 of 1,261 people. Opening every branch at once would make the chart too wide to read.',
    )
    expect(expandNotice(150, 400, true)).toContain('of 400 people and agents')
  })
})
