import { useEffect, useRef } from 'react'

const KEY = 'agnes:artifacts-return-scroll'
const MAX_AGE_MS = 30 * 60_000
const DETAIL_PATH = /^\/(artifacts\/[^/]+|apps\/detail\/[^/]+)\/?$/

type Saved = { href: string; y: number; at: number }

function here(): string {
  const params = new URLSearchParams(window.location.search)
  params.sort()
  const query = params.toString()
  return window.location.pathname.replace(/\/$/, '') + (query ? `?${query}` : '')
}

export function isDetailHref(href: string): boolean {
  try {
    const url = new URL(href, window.location.origin)
    return url.origin === window.location.origin && DETAIL_PATH.test(url.pathname)
  } catch {
    return false
  }
}

export function rememberScroll(): void {
  try {
    const saved: Saved = { href: here(), y: window.scrollY, at: Date.now() }
    window.sessionStorage.setItem(KEY, JSON.stringify(saved))
  } catch {
    return
  }
}

function cameBack(): boolean {
  if (isDetailHref(document.referrer)) return true
  const entry = window.performance?.getEntriesByType?.('navigation')[0] as
    | PerformanceNavigationTiming
    | undefined
  return entry?.type === 'back_forward'
}

export function takeScroll(now = Date.now(), returning = cameBack()): number | null {
  try {
    const raw = window.sessionStorage.getItem(KEY)
    if (!raw) return null
    window.sessionStorage.removeItem(KEY)
    if (!returning) return null
    const saved = JSON.parse(raw) as Partial<Saved>
    if (saved.href !== here() || typeof saved.y !== 'number' || saved.y <= 0) return null
    if (typeof saved.at !== 'number' || now - saved.at > MAX_AGE_MS) return null
    return saved.y
  } catch {
    return null
  }
}

const HOLD_FRAMES = 60
const USER_SCROLL = ['wheel', 'touchstart', 'keydown', 'mousedown'] as const

export function holdScroll(y: number): () => void {
  let frames = 0
  let frame = 0
  const stop = () => {
    window.cancelAnimationFrame(frame)
    for (const type of USER_SCROLL) window.removeEventListener(type, stop)
  }
  const step = () => {
    if (Math.abs(window.scrollY - y) > 2) window.scrollTo(0, y)
    frames += 1
    if (frames < HOLD_FRAMES) frame = window.requestAnimationFrame(step)
    else stop()
  }
  for (const type of USER_SCROLL) window.addEventListener(type, stop, { passive: true })
  frame = window.requestAnimationFrame(step)
  return stop
}

export function useReturnScroll(ready: boolean, enabled: boolean): void {
  const done = useRef(false)
  useEffect(() => {
    if (!enabled) return
    const onClick = (event: MouseEvent) => {
      if (event.defaultPrevented || event.button !== 0) return
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
      const link = (event.target as Element | null)?.closest?.('a[href]')
      if (!link || link.getAttribute('target') === '_blank') return
      if (isDetailHref(link.getAttribute('href') ?? '')) rememberScroll()
    }
    document.addEventListener('click', onClick)
    return () => document.removeEventListener('click', onClick)
  }, [enabled])
  useEffect(() => {
    if (!enabled || !ready || done.current) return
    done.current = true
    const y = takeScroll()
    if (y !== null) holdScroll(y)
  }, [enabled, ready])
}
