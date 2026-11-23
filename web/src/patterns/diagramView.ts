export interface DiagramSize {
  width: number
  height: number
}

export interface DiagramView {
  scale: number
  x: number
  y: number
}

export const MIN_DIAGRAM_SCALE = 0.1
export const MAX_DIAGRAM_SCALE = 8
export const DIAGRAM_ZOOM_STEP = 1.25
const FIT_MARGIN = 24

const clampScale = (scale: number): number =>
  Math.min(MAX_DIAGRAM_SCALE, Math.max(MIN_DIAGRAM_SCALE, scale))

export function fitDiagram(box: DiagramSize, content: DiagramSize): DiagramView {
  if (box.width <= 0 || box.height <= 0 || content.width <= 0 || content.height <= 0)
    return { scale: 1, x: 0, y: 0 }
  const room = {
    width: Math.max(1, box.width - 2 * FIT_MARGIN),
    height: Math.max(1, box.height - 2 * FIT_MARGIN),
  }
  const scale = clampScale(Math.min(room.width / content.width, room.height / content.height))
  return {
    scale,
    x: (box.width - content.width * scale) / 2,
    y: (box.height - content.height * scale) / 2,
  }
}

export function zoomDiagram(
  view: DiagramView,
  factor: number,
  at: { x: number; y: number },
): DiagramView {
  const scale = clampScale(view.scale * factor)
  const ratio = scale / view.scale
  return { scale, x: at.x - (at.x - view.x) * ratio, y: at.y - (at.y - view.y) * ratio }
}

const VIEWBOX_SEPARATOR = /[\s,]+/
const PIXELS = /^\s*(\d+(?:\.\d+)?)(?:px)?\s*$/

function pixels(value: string | null): number | null {
  const match = value ? PIXELS.exec(value) : null
  return match ? Number(match[1]) : null
}

export function diagramSize(svg: SVGSVGElement): DiagramSize | null {
  const parts = svg.getAttribute('viewBox')?.trim().split(VIEWBOX_SEPARATOR).map(Number)
  if (parts?.length === 4) {
    const [, , width = 0, height = 0] = parts
    if (Number.isFinite(width) && Number.isFinite(height) && width > 0 && height > 0)
      return { width, height }
  }
  const width = pixels(svg.getAttribute('width'))
  const height = pixels(svg.getAttribute('height'))
  return width && height ? { width, height } : null
}
