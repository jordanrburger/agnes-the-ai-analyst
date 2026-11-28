export const PAGE_SCROLL_QUERY = '(pointer: coarse) and (max-width: 1024px)'

export type ScrollBlock = 'start' | 'center' | 'end' | 'nearest'

export interface PageViewport {
  scrollY: number
  frameTop: number
  barBottom: number
  height: number
}

export interface HeightReport {
  height: number
  fit: boolean
  reader: boolean
}

export interface ScrollIntoRequest {
  top: number
  bottom: number
  block: ScrollBlock
  smooth: boolean
}

const MAX_HEIGHT = 200_000
const LOOP_STREAK = 3
const LOOP_SLACK_PX = 2

export function readerOffset(view: PageViewport): number {
  return Math.max(0, Math.round(view.barBottom - view.frameTop))
}

export function frameView(view: PageViewport): { top: number; bottom: number } {
  return {
    top: Math.round(view.barBottom - view.frameTop),
    bottom: Math.round(view.height - view.frameTop),
  }
}

export function scrollTarget(view: PageViewport, request: ScrollIntoRequest): number | null {
  const top = view.frameTop + request.top
  const bottom = view.frameTop + request.bottom
  const block =
    request.block === 'nearest'
      ? top < view.barBottom
        ? 'start'
        : bottom > view.height
          ? 'end'
          : null
      : request.block
  if (block === null) return null
  if (block === 'start' && request.top <= 0) return 0
  const delta =
    block === 'start'
      ? top - view.barBottom
      : block === 'end'
        ? bottom - view.height
        : (top + bottom) / 2 - (view.barBottom + view.height) / 2
  return Math.max(0, Math.round(view.scrollY + delta))
}

function finite(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

export function heightReport(message: Record<string, unknown>): HeightReport | null {
  if (message.type !== 'pub-height' || !finite(message.h)) return null
  const height = Math.ceil(message.h)
  const reader = message.reader === true
  if (height <= 0 || height > MAX_HEIGHT) return { height: 0, fit: false, reader }
  return { height, fit: message.fit === true, reader }
}

export function fitFrom(message: Record<string, unknown>): number | null {
  if (message.type !== 'pub-fit-from' || !finite(message.y)) return null
  return Math.max(0, Math.round(message.y))
}

export function scrollIntoRequest(message: Record<string, unknown>): ScrollIntoRequest | null {
  if (message.type !== 'pub-scroll-into' || !finite(message.top) || !finite(message.bottom))
    return null
  const block =
    message.block === 'center' || message.block === 'end' || message.block === 'nearest'
      ? message.block
      : 'start'
  return {
    top: message.top,
    bottom: Math.max(message.top, message.bottom),
    block,
    smooth: message.smooth === true,
  }
}

export interface LoopGuard {
  note: (applied: number, next: number, reader?: boolean) => boolean
  reset: () => void
}

export function loopGuard(): LoopGuard {
  let growth = 0
  let streak = 0
  return {
    note: (applied, next, reader = false) => {
      const grew = next - applied
      if (grew > 0 && reader) return false
      if (grew <= 0) {
        streak = 0
        growth = 0
        return false
      }
      streak = Math.abs(grew - growth) <= LOOP_SLACK_PX ? streak + 1 : 1
      growth = grew
      return streak >= LOOP_STREAK
    },
    reset: () => {
      growth = 0
      streak = 0
    },
  }
}
