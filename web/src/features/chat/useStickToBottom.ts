import { useCallback, useEffect, useRef, useState } from 'react'

const NEAR_BOTTOM_PX = 80
const REVEAL_MARGIN_PX = 16

export const useStickToBottom = (contentKey: unknown, followKey: number) => {
  const ref = useRef<HTMLDivElement | null>(null)
  const [atBottom, setAtBottom] = useState(true)
  const held = useRef(false)

  const onScroll = useCallback(() => {
    const el = ref.current
    if (!el) return
    const near = el.scrollHeight - el.scrollTop - el.clientHeight <= NEAR_BOTTOM_PX
    if (near) held.current = false
    setAtBottom(near)
  }, [])

  const jump = useCallback(() => {
    const el = ref.current
    if (!el) return
    held.current = false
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

  return { ref, atBottom, onScroll, jump, reveal }
}
