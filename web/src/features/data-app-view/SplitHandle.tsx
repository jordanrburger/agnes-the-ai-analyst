import { useRef, type KeyboardEvent, type PointerEvent } from 'react'

export const MIN_SHARE = 20
export const MAX_SHARE = 80
export const DEFAULT_SHARE = 45
const KEY_STEP = 5
const STORAGE_KEY = 'agnes.app-ask.share'

export function clampShare(value: number): number {
  return Math.min(MAX_SHARE, Math.max(MIN_SHARE, Math.round(value)))
}

export function readShare(): number {
  try {
    const raw = Number(window.localStorage.getItem(STORAGE_KEY))
    return Number.isFinite(raw) && raw > 0 ? clampShare(raw) : DEFAULT_SHARE
  } catch {
    return DEFAULT_SHARE
  }
}

export function saveShare(value: number): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, String(value))
  } catch {
    return
  }
}

export function SplitHandle({
  share,
  onChange,
  area,
}: {
  share: number
  onChange: (share: number) => void
  area: () => HTMLElement | null
}) {
  const dragging = useRef(false)
  const move = (clientY: number) => {
    const box = area()?.getBoundingClientRect()
    if (!box || box.height === 0) return
    onChange(clampShare(((box.bottom - clientY) / box.height) * 100))
  }
  const end = (event: PointerEvent<HTMLDivElement>) => {
    if (!dragging.current) return
    dragging.current = false
    delete document.documentElement.dataset.viewerResizing
    if (event.currentTarget.hasPointerCapture?.(event.pointerId))
      event.currentTarget.releasePointerCapture(event.pointerId)
    saveShare(share)
  }
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const moves: Record<string, number> = {
      ArrowUp: share + KEY_STEP,
      ArrowDown: share - KEY_STEP,
      Home: MAX_SHARE,
      End: MIN_SHARE,
    }
    if (!(event.key in moves)) return
    event.preventDefault()
    const next = clampShare(moves[event.key]!)
    onChange(next)
    saveShare(next)
  }
  return (
    <div
      role="separator"
      aria-orientation="horizontal"
      aria-label="Resize the conversation"
      aria-valuemin={MIN_SHARE}
      aria-valuemax={MAX_SHARE}
      aria-valuenow={share}
      tabIndex={0}
      className="tw:z-10 tw:flex tw:h-3 tw:shrink-0 tw:cursor-ns-resize tw:touch-none tw:items-center tw:justify-center tw:border-t tw:border-border tw:bg-background tw:hover:bg-muted tw:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-inset tw:focus-visible:ring-ring"
      onPointerDown={(event) => {
        if (event.button !== 0) return
        event.preventDefault()
        event.currentTarget.setPointerCapture?.(event.pointerId)
        dragging.current = true
        document.documentElement.dataset.viewerResizing = ''
      }}
      onPointerMove={(event) => {
        if (dragging.current) move(event.clientY)
      }}
      onPointerUp={end}
      onPointerCancel={end}
      onLostPointerCapture={end}
      onKeyDown={onKeyDown}
      onDoubleClick={() => {
        onChange(DEFAULT_SHARE)
        saveShare(DEFAULT_SHARE)
      }}
    >
      <span aria-hidden className="tw:h-1 tw:w-9 tw:rounded-full tw:bg-border" />
    </div>
  )
}
