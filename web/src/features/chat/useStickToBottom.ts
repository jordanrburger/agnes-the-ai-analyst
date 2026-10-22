import { useCallback, useEffect, useRef, useState } from 'react'

const NEAR_BOTTOM_PX = 80

export const useStickToBottom = (contentKey: unknown, followKey: number) => {
  const ref = useRef<HTMLDivElement | null>(null)
  const [atBottom, setAtBottom] = useState(true)

  const onScroll = useCallback(() => {
    const el = ref.current
    if (!el) return
    setAtBottom(el.scrollHeight - el.scrollTop - el.clientHeight <= NEAR_BOTTOM_PX)
  }, [])

  const jump = useCallback(() => {
    const el = ref.current
    if (!el) return
    el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
    setAtBottom(true)
  }, [])

  const [followed, setFollowed] = useState(followKey)
  if (followed !== followKey) {
    setFollowed(followKey)
    setAtBottom(true)
  }

  useEffect(() => {
    const el = ref.current
    if (el && atBottom) el.scrollTop = el.scrollHeight
  }, [contentKey, atBottom])

  return { ref, atBottom, onScroll, jump }
}
