import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { isDetailHref, rememberScroll, takeScroll } from './returnScroll'

describe('return scroll', () => {
  beforeEach(() => {
    window.sessionStorage.clear()
    window.history.replaceState(null, '', '/artifacts?kind=App&view=mine')
    Object.defineProperty(window, 'scrollY', { value: 840, configurable: true })
  })
  afterEach(() => {
    Object.defineProperty(window, 'scrollY', { value: 0, configurable: true })
  })

  it('knows a detail link from the list and other places', () => {
    expect(isDetailHref('/artifacts/abc?return=%2Fartifacts')).toBe(true)
    expect(isDetailHref('/apps/detail/ceo-scorecard')).toBe(true)
    expect(isDetailHref('/artifacts?view=systems')).toBe(false)
    expect(isDetailHref('/library')).toBe(false)
    expect(isDetailHref('https://apps.example.com/apps/detail/x')).toBe(false)
  })

  it('gives the place back once, on the same list in any parameter order', () => {
    rememberScroll()
    window.history.replaceState(null, '', '/artifacts?view=mine&kind=App')
    expect(takeScroll(Date.now(), true)).toBe(840)
    expect(takeScroll(Date.now(), true)).toBeNull()
  })

  it('forgets the place when the list is reached some other way', () => {
    rememberScroll()
    expect(takeScroll(Date.now(), false)).toBeNull()
    expect(takeScroll(Date.now(), true)).toBeNull()
  })

  it('ignores a different list and an old visit', () => {
    rememberScroll()
    window.history.replaceState(null, '', '/artifacts')
    expect(takeScroll(Date.now(), true)).toBeNull()
    window.history.replaceState(null, '', '/artifacts?kind=App&view=mine')
    rememberScroll()
    expect(takeScroll(Date.now() + 31 * 60_000, true)).toBeNull()
  })
})
