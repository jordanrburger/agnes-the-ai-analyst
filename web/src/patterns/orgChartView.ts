export interface ChartView {
  k: number
  x: number
  y: number
}

export interface Size {
  width: number
  height: number
}

export interface Rect {
  x: number
  y: number
  w: number
  h: number
}

export interface Point {
  x: number
  y: number
}

export const MIN_ZOOM = 0.15
export const MAX_ZOOM = 2
export const ZOOM_STEP = 1.25
export const FIT_PAD = 32
export const READABLE_ZOOM = 0.6
export const KEEP_IN_VIEW = 96
export const REVEAL_PAD = 40

export function clampZoom(k: number): number {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, k))
}

export function zoomAt(view: ChartView, k: number, at: Point): ChartView {
  const next = clampZoom(k)
  const worldX = (at.x - view.x) / view.k
  const worldY = (at.y - view.y) / view.k
  return { k: next, x: at.x - worldX * next, y: at.y - worldY * next }
}

export function zoomStep(view: ChartView, direction: 1 | -1, viewport: Size): ChartView {
  const factor = direction === 1 ? ZOOM_STEP : 1 / ZOOM_STEP
  return zoomAt(view, view.k * factor, { x: viewport.width / 2, y: viewport.height / 2 })
}

export function fitView(content: Size, viewport: Size): ChartView {
  const k = Math.min(
    1,
    Math.max(
      MIN_ZOOM,
      Math.min(
        (viewport.width - 2 * FIT_PAD) / content.width,
        (viewport.height - 2 * FIT_PAD) / content.height,
      ),
    ),
  )
  return {
    k,
    x: (viewport.width - content.width * k) / 2,
    y: Math.max(FIT_PAD / 2, (viewport.height - content.height * k) / 2),
  }
}

export function fitReadable(content: Size, viewport: Size): ChartView {
  const fitted = fitView(content, viewport)
  if (fitted.k >= READABLE_ZOOM) return { ...fitted, y: FIT_PAD / 2 }
  return { k: READABLE_ZOOM, x: FIT_PAD / 2, y: FIT_PAD / 2 }
}

export function flyView(box: Rect, viewport: Size, k: number, down = 0.4): ChartView {
  const next = clampZoom(k)
  return {
    k: next,
    x: viewport.width / 2 - (box.x + box.w / 2) * next,
    y: viewport.height * down - (box.y + box.h / 2) * next,
  }
}

export function visibleRect(view: ChartView, viewport: Size): Rect {
  return {
    x: -view.x / view.k,
    y: -view.y / view.k,
    w: viewport.width / view.k,
    h: viewport.height / view.k,
  }
}

export function revealView(view: ChartView, box: Rect, viewport: Size): ChartView {
  const left = box.x * view.k + view.x
  const top = box.y * view.k + view.y
  const right = left + box.w * view.k
  const bottom = top + box.h * view.k
  let { x, y } = view
  if (left < REVEAL_PAD) x += REVEAL_PAD - left
  else if (right > viewport.width - REVEAL_PAD) x -= right - (viewport.width - REVEAL_PAD)
  if (top < REVEAL_PAD) y += REVEAL_PAD - top
  else if (bottom > viewport.height - REVEAL_PAD) y -= bottom - (viewport.height - REVEAL_PAD)
  return x === view.x && y === view.y ? view : { ...view, x, y }
}

export function clampView(view: ChartView, content: Size, viewport: Size): ChartView {
  const width = content.width * view.k
  const height = content.height * view.k
  const keepX = Math.min(KEEP_IN_VIEW, width, viewport.width)
  const keepY = Math.min(KEEP_IN_VIEW, height, viewport.height)
  return {
    k: view.k,
    x: Math.min(viewport.width - keepX, Math.max(keepX - width, view.x)),
    y: Math.min(viewport.height - keepY, Math.max(keepY - height, view.y)),
  }
}

export function pinchView(
  start: ChartView,
  from: readonly [Point, Point],
  now: readonly [Point, Point],
): ChartView {
  const before = Math.hypot(from[0].x - from[1].x, from[0].y - from[1].y)
  const after = Math.hypot(now[0].x - now[1].x, now[0].y - now[1].y)
  const centre = { x: (from[0].x + from[1].x) / 2, y: (from[0].y + from[1].y) / 2 }
  const moved = { x: (now[0].x + now[1].x) / 2, y: (now[0].y + now[1].y) / 2 }
  const zoomed = zoomAt(start, before > 0 ? start.k * (after / before) : start.k, centre)
  return { ...zoomed, x: zoomed.x + moved.x - centre.x, y: zoomed.y + moved.y - centre.y }
}

export function anchoredView(before: Rect, after: Rect, view: ChartView): ChartView {
  return {
    k: view.k,
    x: view.x + (before.x - after.x) * view.k,
    y: view.y + (before.y - after.y) * view.k,
  }
}

export function viewFromScroll(plan: { left: number; top: number }): ChartView {
  return { k: 1, x: -plan.left, y: -plan.top }
}

export type ChartDetail = 'far' | 'mid' | 'near'

export const DETAIL_FAR_BELOW = 0.5
export const DETAIL_NEAR_FROM = 1.3

export function detailLevel(k: number): ChartDetail {
  return k < DETAIL_FAR_BELOW ? 'far' : k >= DETAIL_NEAR_FROM ? 'near' : 'mid'
}

export function zoomWithin(level: ChartDetail, k: number): number {
  if (level === 'far') return Math.min(k, DETAIL_FAR_BELOW - 0.01)
  if (level === 'near') return Math.max(k, DETAIL_NEAR_FROM)
  return Math.min(Math.max(k, DETAIL_FAR_BELOW), DETAIL_NEAR_FROM - 0.01)
}

export function percent(view: ChartView): number {
  return Math.round(view.k * 100)
}

export interface MinimapScale {
  scale: number
  offsetX: number
  offsetY: number
}

export function minimapScale(content: Size, mini: Size): MinimapScale {
  const scale = Math.min(mini.width / content.width, mini.height / content.height)
  return {
    scale,
    offsetX: (mini.width - content.width * scale) / 2,
    offsetY: (mini.height - content.height * scale) / 2,
  }
}

export function minimapPoint(scale: MinimapScale, at: Point): Point {
  return { x: (at.x - scale.offsetX) / scale.scale, y: (at.y - scale.offsetY) / scale.scale }
}
