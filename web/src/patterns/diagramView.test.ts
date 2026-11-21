import { describe, expect, it } from 'vitest'
import { MAX_DIAGRAM_SCALE, fitDiagram, zoomDiagram } from './diagramView'

describe('diagram view', () => {
  it('fits a wide diagram to the screen and centres it', () => {
    const view = fitDiagram({ width: 1048, height: 648 }, { width: 2000, height: 300 })
    expect(view.scale).toBeCloseTo(0.5)
    expect(view.x).toBeCloseTo(24)
    expect(view.y).toBeCloseTo(249)
  })

  it('enlarges a small diagram up to the zoom limit', () => {
    expect(fitDiagram({ width: 4000, height: 4000 }, { width: 100, height: 100 }).scale).toBe(
      MAX_DIAGRAM_SCALE,
    )
  })

  it('keeps the point under the pointer still while zooming', () => {
    const view = zoomDiagram({ scale: 1, x: 10, y: 20 }, 2, { x: 110, y: 120 })
    expect(view).toEqual({ scale: 2, x: -90, y: -80 })
  })
})
