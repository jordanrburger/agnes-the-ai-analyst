import { describe, expect, it } from 'vitest'
import {
  FIT_PAD,
  MAX_ZOOM,
  MIN_ZOOM,
  READABLE_ZOOM,
  anchoredView,
  clampView,
  fitReadable,
  fitView,
  flyView,
  minimapPoint,
  minimapScale,
  pinchView,
  revealView,
  visibleRect,
  zoomAt,
  zoomStep,
} from './orgChartView'

const viewport = { width: 800, height: 500 }

describe('zoom', () => {
  it('keeps the point under the cursor fixed and clamps to the limits', () => {
    const view = { k: 1, x: -200, y: -40 }
    const at = { x: 300, y: 120 }
    const next = zoomAt(view, 1.5, at)
    expect((at.x - next.x) / next.k).toBeCloseTo((at.x - view.x) / view.k)
    expect((at.y - next.y) / next.k).toBeCloseTo((at.y - view.y) / view.k)
    expect(zoomAt(view, 50, at).k).toBe(MAX_ZOOM)
    expect(zoomAt(view, 0.001, at).k).toBe(MIN_ZOOM)
  })

  it('steps around the middle of the viewport', () => {
    const next = zoomStep({ k: 1, x: 0, y: 0 }, 1, viewport)
    expect(next.k).toBeCloseTo(1.25)
    expect((400 - next.x) / next.k).toBeCloseTo(400)
  })

  it('scales by the distance between two fingers and follows their middle', () => {
    const start = { k: 1, x: 0, y: 0 }
    const next = pinchView(
      start,
      [
        { x: 100, y: 100 },
        { x: 200, y: 100 },
      ],
      [
        { x: 90, y: 110 },
        { x: 290, y: 110 },
      ],
    )
    expect(next.k).toBeCloseTo(2)
    expect(100 * next.k + next.x).toBeCloseTo(90)
    expect(100 * next.k + next.y).toBeCloseTo(110)
  })
})

describe('fit and fly', () => {
  it('fits a big chart whole and never enlarges a small one', () => {
    const big = fitView({ width: 4000, height: 1500 }, viewport)
    expect(4000 * big.k).toBeLessThanOrEqual(viewport.width)
    expect(1500 * big.k).toBeLessThanOrEqual(viewport.height)
    expect(big.x + 2000 * big.k).toBeCloseTo(400)
    expect(fitView({ width: 300, height: 200 }, viewport).k).toBe(1)
    expect(fitView({ width: 90000, height: 90000 }, viewport).k).toBe(MIN_ZOOM)
  })

  it('fits a chart from the top, only down to a readable zoom, starting at the left when it is wider', () => {
    const wide = fitReadable({ width: 2460, height: 590 }, { width: 980, height: 700 })
    expect(wide).toEqual({ k: READABLE_ZOOM, x: FIT_PAD / 2, y: FIT_PAD / 2 })
    const small = fitReadable({ width: 300, height: 200 }, { width: 980, height: 700 })
    expect(small).toEqual({ k: 1, x: (980 - 300) / 2, y: FIT_PAD / 2 })
  })

  it('flies so the card sits in the middle, a little above the centre', () => {
    const box = { x: 1000, y: 600, w: 224, h: 88 }
    const view = flyView(box, viewport, 1)
    expect(box.x * view.k + view.x + box.w / 2).toBeCloseTo(400)
    expect(box.y * view.k + view.y + box.h / 2).toBeCloseTo(200)
    expect(flyView(box, viewport, 9).k).toBe(MAX_ZOOM)
  })

  it('pans only as far as needed to bring a card into view', () => {
    const view = { k: 1, x: 0, y: 0 }
    const inside = { x: 100, y: 100, w: 224, h: 88 }
    expect(revealView(view, inside, viewport)).toBe(view)
    const right = revealView(view, { x: 900, y: 100, w: 224, h: 88 }, viewport)
    expect(900 + right.x + 224).toBeLessThanOrEqual(viewport.width)
    expect(right.y).toBe(0)
    const above = revealView({ k: 1, x: 0, y: -500 }, inside, viewport)
    expect(above.y + 100).toBeGreaterThanOrEqual(0)
  })

  it('keeps part of the chart in view and the anchor card where it was', () => {
    const lost = clampView({ k: 1, x: -9000, y: 9000 }, { width: 2000, height: 1000 }, viewport)
    expect(lost.x + 2000).toBeGreaterThan(0)
    expect(lost.y).toBeLessThan(viewport.height)
    const moved = anchoredView(
      { x: 500, y: 100, w: 224, h: 88 },
      { x: 1700, y: 100, w: 224, h: 88 },
      { k: 0.5, x: -100, y: 0 },
    )
    expect(1700 * moved.k + moved.x).toBeCloseTo(500 * 0.5 - 100)
  })

  it('reads the visible rectangle for the minimap and maps a click back', () => {
    expect(visibleRect({ k: 0.5, x: -100, y: -50 }, viewport)).toEqual({
      x: 200,
      y: 100,
      w: 1600,
      h: 1000,
    })
    const scale = minimapScale({ width: 2000, height: 1000 }, { width: 200, height: 132 })
    expect(scale.scale).toBeCloseTo(0.1)
    expect(minimapPoint(scale, { x: 100, y: 66 })).toEqual({ x: 1000, y: 500 })
  })
})
