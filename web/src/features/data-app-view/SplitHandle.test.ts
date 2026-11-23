import { beforeEach, describe, expect, it } from 'vitest'
import { clampWidth, readWidth, saveWidth } from './SplitHandle'

describe('conversation width', () => {
  beforeEach(() => window.localStorage.clear())

  it('keeps the app and the conversation usable', () => {
    expect(clampWidth(100)).toBe(280)
    expect(clampWidth(900)).toBe(560)
    expect(clampWidth(500, 600)).toBe(360)
    expect(clampWidth(300.4)).toBe(300)
  })

  it('remembers the width and falls back to the default', () => {
    expect(readWidth()).toBe(340)
    saveWidth(420)
    expect(readWidth()).toBe(420)
    window.localStorage.setItem('agnes.app-ask.width', 'abc')
    expect(readWidth()).toBe(340)
  })
})
