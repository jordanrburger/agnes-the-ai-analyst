import { useCallback, useEffect, useRef, useState, type MouseEvent, type TouchEvent } from 'react'
import { LONG_PRESS_MS, LONG_PRESS_SLOP, SWIPE_EDGE, SWIPE_MIN } from './rowActions'

export interface RowGestureOptions {
  enabled: boolean
  onLongPress: () => void
  onSwipe: () => void
}

interface Start {
  x: number
  y: number
  swipeable: boolean
}

const MAX_SLIDE = 96

export function isSwipe(dx: number, dy: number): boolean {
  return dx < 0 && -dx > SWIPE_MIN && -dx > 2 * Math.abs(dy)
}

export function startsInsideEdges(x: number, width: number): boolean {
  return x > SWIPE_EDGE && x < width - SWIPE_EDGE
}

export function useRowGestures({ enabled, onLongPress, onSwipe }: RowGestureOptions) {
  const start = useRef<Start | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const handled = useRef(false)
  const [offset, setOffset] = useState(0)
  const longPress = useRef(onLongPress)
  const swipe = useRef(onSwipe)
  useEffect(() => {
    longPress.current = onLongPress
    swipe.current = onSwipe
  })
  useEffect(() => () => clearTimeout(timer.current), [])

  const onTouchStart = useCallback(
    (event: TouchEvent) => {
      if (!enabled || event.touches.length !== 1) return
      const touch = event.touches[0]
      if (!touch) return
      handled.current = false
      start.current = {
        x: touch.clientX,
        y: touch.clientY,
        swipeable: startsInsideEdges(touch.clientX, window.innerWidth),
      }
      clearTimeout(timer.current)
      timer.current = setTimeout(() => {
        handled.current = true
        start.current = null
        setOffset(0)
        longPress.current()
      }, LONG_PRESS_MS)
    },
    [enabled],
  )

  const onTouchMove = useCallback((event: TouchEvent) => {
    const origin = start.current
    const touch = event.touches[0]
    if (!origin || !touch) return
    const dx = touch.clientX - origin.x
    const dy = touch.clientY - origin.y
    if (Math.abs(dx) > LONG_PRESS_SLOP || Math.abs(dy) > LONG_PRESS_SLOP)
      clearTimeout(timer.current)
    if (origin.swipeable && dx < 0 && -dx > LONG_PRESS_SLOP && -dx > 2 * Math.abs(dy))
      setOffset(Math.max(dx, -MAX_SLIDE))
    else setOffset(0)
  }, [])

  const finish = useCallback((event: TouchEvent, cancelled: boolean) => {
    clearTimeout(timer.current)
    const origin = start.current
    start.current = null
    setOffset(0)
    const touch = event.changedTouches[0]
    if (cancelled || !origin || !touch || !origin.swipeable) return
    if (isSwipe(touch.clientX - origin.x, touch.clientY - origin.y)) {
      handled.current = true
      swipe.current()
    }
  }, [])

  const onTouchEnd = useCallback((event: TouchEvent) => finish(event, false), [finish])
  const onTouchCancel = useCallback((event: TouchEvent) => finish(event, true), [finish])

  const swallowClick = useCallback((event: MouseEvent) => {
    if (!handled.current) return false
    handled.current = false
    event.preventDefault()
    return true
  }, [])

  return {
    offset,
    swallowClick,
    handlers: { onTouchStart, onTouchMove, onTouchEnd, onTouchCancel },
  }
}
