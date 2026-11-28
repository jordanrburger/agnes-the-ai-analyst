import { describe, expect, it } from 'vitest'
import { clampHeight, clampWidth, fitDock, parseDock } from './designerDock'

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

  it('keeps a resized dock between its limits for the window and the room beside the diagram', () => {
    expect(clampHeight(100, 900)).toBe(240)
    expect(clampHeight(2000, 900)).toBe(780)
    expect(clampWidth(100, 1440)).toBe(320)
    expect(clampWidth(2000, 1440)).toBe(720)
    expect(clampWidth(2000, 1000)).toBe(504)
  })

  it('fits a saved dock to the room it has and docks at the bottom when the right has none', () => {
    const saved = { placement: 'right' as const, height: 780, width: 720 }
    expect(fitDock(saved, 1400, 900)).toMatchObject({
      placement: 'right',
      height: 780,
      width: 720,
      canDockRight: true,
    })
    expect(fitDock(saved, 1086, 600)).toMatchObject({
      placement: 'right',
      height: 480,
      width: 590,
      maxWidth: 590,
    })
    expect(fitDock(saved, 746, 600)).toMatchObject({ placement: 'bottom', canDockRight: false })
    expect(fitDock(saved, null, 900)).toMatchObject({ placement: 'bottom', canDockRight: false })
  })
})
