import { describe, expect, it } from 'vitest'
import { inlineDiff, lineDiff } from './lineDiff'

const changedWords = (before: string, after: string) =>
  inlineDiff(lineDiff(before, after) ?? []).map((row) =>
    row.parts ? row.parts.filter((part) => part.kind !== 'same').map((part) => part.text) : null,
  )

describe('inlineDiff', () => {
  it('marks only the changed words of an edited line and leaves rewritten lines whole', () => {
    expect(changedWords('Total: 120 people\nkeep', 'Total: 125 people\nkeep')).toEqual([
      ['120'],
      ['125'],
      null,
    ])
    expect(changedWords('alpha beta', 'gamma delta')).toEqual([null, null])
  })
})
