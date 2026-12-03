import { describe, expect, it } from 'vitest'
import { clampHeight, clampWidth, fitDock, parseDock } from './designerDock'

describe('designer dock layout', () => {
  it('reads a stored layout and falls back to the right side for anything else', () => {
    expect(parseDock('{"placement":"right","height":300,"width":480}')).toEqual({
      placement: 'right',
      height: 300,
      width: 480,
    })
    expect(parseDock('{"placement":"left","height":-5,"width":"wide"}')).toEqual({
      placement: 'right',
      height: null,
      width: null,
    })
    expect(parseDock('not json')).toEqual({ placement: 'right', height: null, width: null })
    expect(parseDock(null)).toEqual({ placement: 'right', height: null, width: null })
  })

  it('remembers a floating window and keeps it floating wherever the room is', () => {
    const saved = parseDock(
      '{"placement":"float","float":{"right":20,"bottom":30,"width":400,"height":500}}',
    )
    expect(saved).toEqual({
      placement: 'float',
      height: null,
      width: null,
      float: { right: 20, bottom: 30, width: 400, height: 500 },
    })
    expect(fitDock(saved, 700, 800).placement).toBe('float')
  })

  it('keeps a resized dock between its limits for the window and the room beside the diagram', () => {
    expect(clampHeight(100, 900)).toBe(240)
    expect(clampHeight(2000, 900)).toBe(580)
    expect(clampWidth(100, 1440)).toBe(320)
    expect(clampWidth(2000, 1440)).toBe(720)
    expect(clampWidth(2000, 1000)).toBe(624)
  })

  it('fits a saved dock to the room it has and docks at the bottom when the right has none', () => {
    const saved = { placement: 'right' as const, height: 780, width: 720 }
    expect(fitDock(saved, 1400, 900)).toMatchObject({
      placement: 'right',
      height: 580,
      width: 720,
      canDockRight: true,
    })
    expect(fitDock(saved, 1086, 600)).toMatchObject({
      placement: 'right',
      height: 280,
      width: 710,
      maxWidth: 710,
    })
    expect(fitDock(saved, 746, 600)).toMatchObject({ placement: 'right', canDockRight: true })
    expect(fitDock(saved, 666, 600)).toMatchObject({ placement: 'bottom', canDockRight: false })
    expect(fitDock(saved, null, 900)).toMatchObject({ placement: 'bottom', canDockRight: false })
  })

  it('opens the bottom dock at most 40% of the window, leaving the diagram 320px', () => {
    const fresh = { placement: 'bottom' as const, height: null, width: null }
    expect(fitDock(fresh, 1400, 900).bottomHeight).toBe(360)
    expect(fitDock(fresh, 1400, 1300).bottomHeight).toBe(448)
    expect(fitDock({ ...fresh, height: 900 }, 1400, 800).bottomHeight).toBe(480)
  })
})
