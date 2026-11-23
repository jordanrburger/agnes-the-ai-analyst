import { describe, expect, it } from 'vitest'
import { clampHeight, clampWidth, parseDock } from './designerDock'

describe('designer dock layout', () => {
  it('reads a stored layout and falls back to the bottom for anything else', () => {
    expect(parseDock('{"placement":"right","height":300,"width":480}')).toEqual({
      placement: 'right',
      height: 300,
      width: 480,
    })
    expect(parseDock('{"placement":"left","height":-5,"width":"wide"}')).toEqual({
      placement: 'bottom',
      height: null,
      width: null,
    })
    expect(parseDock('not json')).toEqual({ placement: 'bottom', height: null, width: null })
    expect(parseDock(null)).toEqual({ placement: 'bottom', height: null, width: null })
  })

  it('keeps a resized dock between its limits for the window', () => {
    expect(clampHeight(100, 900)).toBe(240)
    expect(clampHeight(2000, 900)).toBe(780)
    expect(clampWidth(100, 1440)).toBe(320)
    expect(clampWidth(2000, 1440)).toBe(720)
    expect(clampWidth(2000, 1000)).toBe(600)
  })
})
