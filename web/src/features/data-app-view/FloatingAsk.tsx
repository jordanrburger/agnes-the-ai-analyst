import { Button } from '@keboola/design'
import {
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
} from 'react'

/** Where the floating window sits, as its distance from the app area's bottom-right corner. */
export interface FloatPlace {
  right: number
  bottom: number
}

const STORAGE_KEY = 'agnes.app-ask.float-place'
const MODE_KEY = 'agnes.app-ask.mode'
const EDGE = 12
const KEY_STEP = 24
const WINDOW_SIZE = {
  width: 440,
  height: 'min(600px, calc(100% - 24px))',
  maxWidth: 'calc(100% - 24px)',
}
export const DEFAULT_PLACE: FloatPlace = { right: 16, bottom: 16 }

export type AskMode = 'dock' | 'float'

export function readAskMode(): AskMode {
  try {
    return window.localStorage.getItem(MODE_KEY) === 'float' ? 'float' : 'dock'
  } catch {
    return 'dock'
  }
}

export function saveAskMode(mode: AskMode): void {
  try {
    window.localStorage.setItem(MODE_KEY, mode)
  } catch {
    return
  }
}

export function readPlace(): FloatPlace {
  try {
    const raw = JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? 'null') as unknown
    if (
      raw &&
      typeof raw === 'object' &&
      Number.isFinite((raw as FloatPlace).right) &&
      Number.isFinite((raw as FloatPlace).bottom)
    )
      return { right: (raw as FloatPlace).right, bottom: (raw as FloatPlace).bottom }
  } catch {
    return DEFAULT_PLACE
  }
  return DEFAULT_PLACE
}

function savePlace(place: FloatPlace): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(place))
  } catch {
    return
  }
}

/** Keep the window fully inside the app area. */
export function clampPlace(
  place: FloatPlace,
  area: { width: number; height: number },
  box: { width: number; height: number },
): FloatPlace {
  const maxRight = Math.max(EDGE, area.width - box.width - EDGE)
  const maxBottom = Math.max(EDGE, area.height - box.height - EDGE)
  return {
    right: Math.round(Math.min(maxRight, Math.max(EDGE, place.right))),
    bottom: Math.round(Math.min(maxBottom, Math.max(EDGE, place.bottom))),
  }
}

const MOVES: Record<string, [number, number]> = {
  ArrowLeft: [KEY_STEP, 0],
  ArrowRight: [-KEY_STEP, 0],
  ArrowUp: [0, KEY_STEP],
  ArrowDown: [0, -KEY_STEP],
}

/**
 * Ask as a window over the app: the app keeps its full size, the person
 * drags the window (or moves it with the arrow keys on its grab bar) off
 * what they are reading, and minimises it to a small pill in the same spot.
 */
export function FloatingAsk({
  area,
  expanded,
  pill,
  children,
}: {
  area: () => HTMLElement | null
  expanded: boolean
  pill: ReactNode
  children: ReactNode
}) {
  const [place, setPlace] = useState(readPlace)
  const box = useRef<HTMLDivElement | null>(null)
  const drag = useRef<{ x: number; y: number; from: FloatPlace } | null>(null)

  const fit = (next: FloatPlace): FloatPlace => {
    const host = area()
    const self = box.current
    if (!host || !self) return next
    return clampPlace(
      next,
      { width: host.clientWidth, height: host.clientHeight },
      { width: self.offsetWidth, height: self.offsetHeight },
    )
  }

  const fitRef = useRef(fit)
  useEffect(() => {
    fitRef.current = fit
  })
  useEffect(() => {
    const refit = () => setPlace((current) => fitRef.current(current))
    refit()
    window.addEventListener('resize', refit)
    return () => window.removeEventListener('resize', refit)
  }, [expanded])

  const onPointerDown = (event: PointerEvent<HTMLButtonElement>) => {
    if (event.button !== 0) return
    event.currentTarget.setPointerCapture(event.pointerId)
    drag.current = { x: event.clientX, y: event.clientY, from: place }
  }
  const onPointerMove = (event: PointerEvent<HTMLButtonElement>) => {
    const start = drag.current
    if (!start) return
    setPlace(
      fit({
        right: start.from.right - (event.clientX - start.x),
        bottom: start.from.bottom - (event.clientY - start.y),
      }),
    )
  }
  const onPointerUp = () => {
    if (!drag.current) return
    drag.current = null
    setPlace((current) => {
      savePlace(current)
      return current
    })
  }
  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    const move = MOVES[event.key]
    if (!move) return
    event.preventDefault()
    const next = fit({ right: place.right + move[0], bottom: place.bottom + move[1] })
    setPlace(next)
    savePlace(next)
  }

  const position = { right: place.right, bottom: place.bottom }
  const windowStyle = { ...position, ...WINDOW_SIZE }
  if (!expanded) {
    return (
      <div
        ref={box}
        className="tw:absolute tw:z-20 tw:rounded-full tw:bg-background tw:shadow-lg"
        style={position}
      >
        {pill}
      </div>
    )
  }
  return (
    <div
      ref={box}
      role="dialog"
      aria-modal="false"
      aria-label="Ask about this app"
      className="tw:absolute tw:z-20 tw:flex tw:flex-col tw:overflow-hidden tw:rounded-xl tw:border tw:border-border tw:bg-background tw:shadow-lg"
      style={windowStyle}
    >
      <Button
        type="button"
        variant="invisible"
        aria-roledescription="move handle"
        aria-label="Move the chat window. Drag it, or use the arrow keys."
        className="tw:flex tw:h-4 tw:min-h-0 tw:w-full tw:shrink-0 tw:rounded-none tw:p-0 tw:cursor-grab tw:touch-none tw:items-center tw:justify-center tw:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-inset tw:focus-visible:ring-ring tw:active:cursor-grabbing"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onKeyDown={onKeyDown}
      >
        <span aria-hidden className="tw:h-1 tw:w-9 tw:rounded-full tw:bg-border" />
      </Button>
      <div className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col">{children}</div>
    </div>
  )
}
