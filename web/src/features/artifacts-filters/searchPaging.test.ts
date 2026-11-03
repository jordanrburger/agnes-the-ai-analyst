import { describe, expect, it } from 'vitest'
import { collapsedRows, collapsesSearch, expandedCount, moreResultsLabel } from './searchPaging'

const RENDER_STEP = 50
const rows = (n: number) => Array.from({ length: n }, (_, i) => `r${i}`)

describe('search paging', () => {
  it('collapses to five rows and names exactly how many the button reveals', () => {
    for (const loaded of [6, 10, 100, 200]) {
      const hidden = loaded - collapsedRows(rows(loaded)).length
      expect(moreResultsLabel(loaded)).toBe(
        `Show ${hidden} more ${hidden === 1 ? 'result' : 'results'}`,
      )
      const shown = Math.min(loaded, expandedCount(loaded, RENDER_STEP))
      expect(shown - 5).toBe(hidden)
    }
  })

  it('offers nothing when five or fewer rows are loaded', () => {
    expect(moreResultsLabel(5)).toBeNull()
    expect(moreResultsLabel(0)).toBeNull()
  })

  it('keeps selection and bulk targets inside the visible rows', () => {
    const checked = new Set(['r2', 'r7', 'r99'])
    const targets = collapsedRows(rows(100)).filter((id) => checked.has(id))
    expect(targets).toEqual(['r2'])
  })

  it('collapses only a search that has not been expanded and has no app rows mixed in', () => {
    expect(collapsesSearch(true, false, 0)).toBe(true)
    expect(collapsesSearch(true, true, 0)).toBe(false)
    expect(collapsesSearch(false, false, 0)).toBe(false)
    expect(collapsesSearch(true, false, 3)).toBe(false)
  })
})
