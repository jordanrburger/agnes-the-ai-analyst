import { describe, expect, it } from 'vitest'
import { markFor, paragraphStep, type ReadingMark } from './readAloudMarks'

const marks: ReadingMark[] = [
  { part: 0, at: 0, text: 'Quarterly review.', block: true },
  { part: 0, at: 0.4, text: 'Revenue grew 12% to $6.8M.', block: true },
  { part: 0, at: 0.7, text: 'Costs fell.', block: false },
  { part: 1, at: 0, text: 'Region: Prague. Revenue: $3.1M.', block: true },
  { part: 1, at: 0.5, text: 'Costs fell.', block: true },
]

describe('read aloud marks', () => {
  it('finds the sentence a selection starts in, using the text before it when it repeats', () => {
    expect(markFor(marks, 'grew 12%')).toBe(1)
    expect(markFor(marks, 'Costs  fell')).toBe(2)
    expect(markFor(marks, 'Costs fell', '$3.1M. ')).toBe(4)
    expect(markFor(marks, 'Prague')).toBe(3)
    expect(markFor(marks, 'not in the reading')).toBeNull()
  })

  it('steps by paragraph, going back to the start of the current one first', () => {
    expect(paragraphStep(marks, { part: 0, at: 0.75 }, 1)).toEqual({ part: 1, at: 0 })
    expect(paragraphStep(marks, { part: 0, at: 0.75 }, -1, 0.05)).toEqual({ part: 0, at: 0.4 })
    expect(paragraphStep(marks, { part: 0, at: 0.42 }, -1, 0.05)).toEqual({ part: 0, at: 0 })
    expect(paragraphStep(marks, { part: 1, at: 0.6 }, 1)).toBeNull()
  })
})
