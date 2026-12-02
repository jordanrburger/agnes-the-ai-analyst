export const HIDE_AFTER_PX = 48
const JITTER_PX = 2
const JUMP_PX = 400

export const CONTENT_SCROLL_EVENT = 'agnes:content-scroll'

export const nextHidden = (hidden: boolean, previousY: number, y: number): boolean => {
  if (y <= HIDE_AFTER_PX) return false
  if (Math.abs(y - previousY) > JUMP_PX) return hidden
  if (y < previousY - JITTER_PX) return false
  if (y > previousY + JITTER_PX) return true
  return hidden
}

export const reportContentScroll = (y: number) => {
  window.dispatchEvent(new CustomEvent(CONTENT_SCROLL_EVENT, { detail: { y } }))
}

export const contentScrollY = (event: Event): number | null => {
  if (!(event instanceof CustomEvent)) return null
  const detail: unknown = event.detail
  if (typeof detail !== 'object' || detail === null || !('y' in detail)) return null
  return typeof detail.y === 'number' && Number.isFinite(detail.y) ? detail.y : null
}

const TEXT_INPUT_TYPES = new Set(['text', 'search', 'email', 'url', 'tel', 'password', 'number'])

export const isTextField = (element: Element | null): boolean => {
  if (element instanceof HTMLTextAreaElement) return true
  if (element instanceof HTMLInputElement) return TEXT_INPUT_TYPES.has(element.type)
  return element instanceof HTMLElement && element.isContentEditable
}
