import { useCallback, useEffect, useRef, useState } from 'react'

const NEAR_BOTTOM_PX = 80
const REVEAL_MARGIN_PX = 16
const USER_GROWTH_MS = 1000
const OPENING_MS = 10_000
const SCROLL_INTENT = 'agnes:scroll-intent'

export const announceScroll = (node: Element) =>
  node.dispatchEvent(new Event(SCROLL_INTENT, { bubbles: true }))

export const useStickToBottom = (contentKey: unknown, followKey: number, openKey?: unknown) => {
  const ref = useRef<HTMLDivElement | null>(null)
  const [atBottom, setAtBottom] = useState(true)
  const [scrollable, setScrollable] = useState(false)
  const held = useRef(false)
  const revealedAt = useRef<number | null>(null)
  const openedAt = useRef<number | null>(null)
  const touchedAt = useRef(-Infinity)
  const following = useRef(atBottom)

  const onScroll = useCallback(() => {
    const el = ref.current
    if (!el) return
    const near = el.scrollHeight - el.scrollTop - el.clientHeight <= NEAR_BOTTOM_PX
    const now = performance.now()
    const opening = openedAt.current !== null && now - openedAt.current < OPENING_MS
    if (
      !near &&
      opening &&
      following.current &&
      !held.current &&
      now - touchedAt.current >= USER_GROWTH_MS
    ) {
      el.scrollTop = el.scrollHeight
      return
    }
    const ownScroll =
      revealedAt.current !== null && Math.abs(el.scrollTop - revealedAt.current) <= 1
    if (near && !ownScroll) held.current = false
    if (!ownScroll) revealedAt.current = null
    setAtBottom(near)
  }, [])

  const jump = useCallback(() => {
    const el = ref.current
    if (!el) return
    held.current = false
    revealedAt.current = null
    el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
    setAtBottom(true)
  }, [])

  const reveal = useCallback((target: HTMLElement | null) => {
    const el = ref.current
    if (!el || !target) return false
    const offset = target.getBoundingClientRect().top - el.getBoundingClientRect().top
    if (offset >= 0) return false
    held.current = true
    el.scrollTop += offset - REVEAL_MARGIN_PX
    revealedAt.current = el.scrollTop
    setAtBottom(false)
    return true
  }, [])

  const [followed, setFollowed] = useState(followKey)
  if (followed !== followKey) {
    setFollowed(followKey)
    setAtBottom(true)
    held.current = false
  }

  useEffect(() => {
    const el = ref.current
    if (el && atBottom && !held.current) el.scrollTop = el.scrollHeight
  }, [contentKey, atBottom])

  following.current = atBottom

  useEffect(() => {
    openedAt.current = performance.now()
    touchedAt.current = -Infinity
  }, [openKey])

  useEffect(() => {
    const el = ref.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const touched = (event: Event) => {
      if (event.type === 'focusin' && !(event.target as Element).matches(':focus-visible')) return
      touchedAt.current = performance.now()
      openedAt.current = null
    }
    const resize = new ResizeObserver(() => {
      setScrollable(el.scrollHeight > el.clientHeight + 1)
      if (held.current) return
      if (!following.current || performance.now() - touchedAt.current < USER_GROWTH_MS) {
        setAtBottom(el.scrollHeight - el.scrollTop - el.clientHeight <= NEAR_BOTTOM_PX)
        return
      }
      el.scrollTop = el.scrollHeight
    })
    const watch = () => {
      resize.disconnect()
      resize.observe(el)
      for (const child of el.children) resize.observe(child)
    }
    watch()
    const children = new MutationObserver(watch)
    children.observe(el, { childList: true })
    const inputs = [
      'pointerdown',
      'click',
      'keydown',
      'wheel',
      'touchstart',
      'touchmove',
      'focusin',
      SCROLL_INTENT,
    ] as const
    for (const type of inputs) el.addEventListener(type, touched, { capture: true, passive: true })
    return () => {
      resize.disconnect()
      children.disconnect()
      for (const type of inputs) el.removeEventListener(type, touched, true)
    }
  }, [])

  return { ref, atBottom, scrollable, onScroll, jump, reveal }
}
