import { beforeEach, describe, expect, it } from 'vitest'
import { clampShare, readShare, saveShare } from './SplitHandle'

describe('conversation share', () => {
  beforeEach(() => window.localStorage.clear())

  it('keeps the app and the conversation usable', () => {
    expect(clampShare(5)).toBe(20)
    expect(clampShare(95)).toBe(80)
    expect(clampShare(42.4)).toBe(42)
  })

  it('remembers the share and falls back to the default', () => {
    expect(readShare()).toBe(45)
    saveShare(35)
    expect(readShare()).toBe(35)
    window.localStorage.setItem('agnes.app-ask.share', 'abc')
    expect(readShare()).toBe(45)
  })
})
