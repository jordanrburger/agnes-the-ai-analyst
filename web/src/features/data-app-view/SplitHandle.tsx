import { useRef, type KeyboardEvent, type PointerEvent } from 'react'

export const MIN_WIDTH = 280
export const MAX_WIDTH = 560
export const DEFAULT_WIDTH = 340
const KEY_STEP = 24
const STORAGE_KEY = 'agnes.app-ask.width'

export function clampWidth(value: number, available = Number.POSITIVE_INFINITY): number {
  const ceiling = Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, available * 0.6))
  return Math.min(ceiling, Math.max(MIN_WIDTH, Math.round(value)))
}

export function readWidth(): number {
  try {
    const raw = Number(window.localStorage.getItem(STORAGE_KEY))
    return Number.isFinite(raw) && raw > 0 ? clampWidth(raw) : DEFAULT_WIDTH
  } catch {
    return DEFAULT_WIDTH
  }
}

export function saveWidth(value: number): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, String(value))
  } catch {
    return
  }
}

export function SplitHandle({
  width,
  onChange,
  area,
}: {
  width: number
  onChange: (width: number) => void
  area: () => HTMLElement | null
}) {
  const dragging = useRef(false)
  const available = () => area()?.getBoundingClientRect().width ?? Number.POSITIVE_INFINITY
  const move = (clientX: number) => {
    const box = area()?.getBoundingClientRect()
    if (!box || box.width === 0) return
    onChange(clampWidth(box.right - clientX, box.width))
  }
  const end = (event: PointerEvent<HTMLDivElement>) => {
    if (!dragging.current) return
    dragging.current = false
    delete document.documentElement.dataset.viewerResizing
    if (event.currentTarget.hasPointerCapture?.(event.pointerId))
      event.currentTarget.releasePointerCapture(event.pointerId)
    saveWidth(width)
  }
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const moves: Record<string, number> = {
      ArrowLeft: width + KEY_STEP,
      ArrowRight: width - KEY_STEP,
      Home: MAX_WIDTH,
      End: MIN_WIDTH,
    }
    if (!(event.key in moves)) return
    event.preventDefault()
    const next = clampWidth(moves[event.key]!, available())
    onChange(next)
    saveWidth(next)
  }
  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize the conversation"
      aria-valuemin={MIN_WIDTH}
      aria-valuemax={MAX_WIDTH}
      aria-valuenow={width}
      tabIndex={0}
      className="tw:z-10 tw:w-1.5 tw:shrink-0 tw:cursor-col-resize tw:touch-none tw:bg-transparent hover:tw:bg-muted focus-visible:tw:bg-muted"
      onPointerDown={(event) => {
        if (event.button !== 0) return
        event.preventDefault()
        event.currentTarget.setPointerCapture?.(event.pointerId)
        dragging.current = true
        document.documentElement.dataset.viewerResizing = ''
      }}
      onPointerMove={(event) => {
        if (dragging.current) move(event.clientX)
      }}
      onPointerUp={end}
      onPointerCancel={end}
      onLostPointerCapture={end}
      onKeyDown={onKeyDown}
      onDoubleClick={() => {
        onChange(DEFAULT_WIDTH)
        saveWidth(DEFAULT_WIDTH)
      }}
    />
  )
}
