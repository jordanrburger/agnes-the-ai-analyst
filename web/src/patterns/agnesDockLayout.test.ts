import { describe, expect, it } from 'vitest'
import {
  canDockRight,
  clampFloat,
  fitDock,
  isDockShortcut,
  parseDockLayout,
  DOCK_MIN_WIDTH,
} from './agnesDockLayout'

const key = (over: Partial<Parameters<typeof isDockShortcut>[0]>) => ({
  key: 'j',
  metaKey: false,
  ctrlKey: false,
  altKey: false,
  shiftKey: false,
  ...over,
})

describe('Agnes dock layout', () => {
  it('offers the right side only while the host keeps its minimum width', () => {
    expect(canDockRight(1100, 960)).toBe(false)
    expect(canDockRight(1400, 960)).toBe(true)
    expect(canDockRight(1100, 480)).toBe(true)
  })

  it('falls back to bottom when the right side does not fit, and remembers the choice', () => {
    const layout = { placement: 'right' as const, width: 500, float: null }
    expect(fitDock(layout, 1100, 960)).toMatchObject({ placement: 'bottom', chosen: 'right' })
    expect(fitDock(layout, 1600, 960)).toMatchObject({ placement: 'right', width: 500 })
  })

  it('keeps the right dock between its minimum and what the host can spare', () => {
    const layout = { placement: 'right' as const, width: 900, float: null }
    expect(fitDock(layout, 1400, 960).width).toBe(1400 - 960 - 16)
    expect(fitDock({ ...layout, width: 100 }, 1600, 480).width).toBe(DOCK_MIN_WIDTH)
  })

  it('keeps a floating window inside the area and at a usable size', () => {
    const box = clampFloat(
      { right: -50, bottom: 2000, width: 2000, height: 100 },
      { width: 800, height: 600 },
    )
    expect(box).toEqual({ right: 12, bottom: 228, width: 776, height: 360 })
  })

  it('shrinks below its usual minimum rather than leave a short area', () => {
    const box = clampFloat(
      { right: 16, bottom: 16, width: 420, height: 520 },
      { width: 600, height: 240 },
    )
    expect(box.height).toBe(216)
    expect(box.bottom).toBe(12)
  })

  it('reads a saved layout and ignores junk', () => {
    expect(parseDockLayout('{"placement":"float","width":480}', 'bottom')).toEqual({
      placement: 'float',
      width: 480,
      float: null,
    })
    expect(parseDockLayout('{"placement":"sideways"}', 'right').placement).toBe('right')
    expect(parseDockLayout('nope', 'bottom').placement).toBe('bottom')
  })

  it('toggles on Cmd+J or Ctrl+J only', () => {
    expect(isDockShortcut(key({ metaKey: true }))).toBe(true)
    expect(isDockShortcut(key({ ctrlKey: true }))).toBe(true)
    expect(isDockShortcut(key({}))).toBe(false)
    expect(isDockShortcut(key({ metaKey: true, shiftKey: true }))).toBe(false)
    expect(isDockShortcut(key({ metaKey: true, repeat: true }))).toBe(false)
    expect(isDockShortcut(key({ key: 'о', code: 'KeyJ', ctrlKey: true }))).toBe(true)
  })
})
