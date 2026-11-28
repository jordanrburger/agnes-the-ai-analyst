import { describe, expect, it } from 'vitest'
import { heightReport, loopGuard, scrollTarget } from './pageScroll'

const view = { scrollY: 1000, frameTop: -876, barBottom: 124, height: 664 }

describe('scrollTarget', () => {
  it('puts a start target right under the bars', () => {
    expect(scrollTarget(view, { top: 3000, bottom: 3040, block: 'start', smooth: false })).toBe(
      3000,
    )
  })

  it('centres a passage between the bars and the bottom edge', () => {
    expect(scrollTarget(view, { top: 3000, bottom: 3040, block: 'center', smooth: false })).toBe(
      2750,
    )
  })

  it('leaves a passage already in view alone and goes to the page top for the top', () => {
    expect(scrollTarget(view, { top: 1100, bottom: 1140, block: 'nearest', smooth: false })).toBe(
      null,
    )
    expect(scrollTarget(view, { top: 0, bottom: 0, block: 'start', smooth: false })).toBe(0)
  })
})

describe('loopGuard', () => {
  it('trips when the frame keeps growing by the same step after each resize', () => {
    const guard = loopGuard()
    expect(guard.note(1000, 1016)).toBe(false)
    expect(guard.note(1016, 1032)).toBe(false)
    expect(guard.note(1032, 1048)).toBe(true)
  })

  it('lets a reader open equal sections one after another', () => {
    const guard = loopGuard()
    expect(guard.note(1000, 1300, true)).toBe(false)
    expect(guard.note(1300, 1600, true)).toBe(false)
    expect(guard.note(1600, 1900, true)).toBe(false)
  })

  it('forgets earlier growth once a reader collapses a section', () => {
    const guard = loopGuard()
    expect(guard.note(1000, 1016)).toBe(false)
    expect(guard.note(1016, 1032)).toBe(false)
    expect(guard.note(1032, 900, true)).toBe(false)
    expect(guard.note(900, 916)).toBe(false)
    expect(guard.note(916, 932)).toBe(false)
  })

  it('lets content that grows by different amounts through', () => {
    const guard = loopGuard()
    expect(guard.note(1000, 1300)).toBe(false)
    expect(guard.note(1300, 1340)).toBe(false)
    expect(guard.note(1340, 2100)).toBe(false)
  })
})

describe('heightReport', () => {
  it('refuses a height no page can scroll to', () => {
    expect(heightReport({ type: 'pub-height', h: 500_000, fit: true })).toEqual({
      height: 0,
      fit: false,
      reader: false,
    })
  })
})
