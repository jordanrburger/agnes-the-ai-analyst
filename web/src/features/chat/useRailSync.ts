import { useEffect, useRef } from 'react'
import { markRailActive, railSessionTarget, reloadRail } from './railBridge'

export const useRailSync = ({
  chatId,
  sessionsUpdatedAt,
  onOpen,
}: {
  chatId: string | null
  sessionsUpdatedAt: number
  onOpen: (chatId: string) => void
}) => {
  const openRef = useRef(onOpen)
  const seen = useRef(sessionsUpdatedAt)

  useEffect(() => {
    openRef.current = onOpen
  })

  useEffect(() => {
    markRailActive(chatId)
    const rail = document.getElementById('rail-history')
    if (!rail) return
    const observer = new MutationObserver(() => markRailActive(chatId))
    observer.observe(rail, { childList: true, subtree: true })
    return () => observer.disconnect()
  }, [chatId])

  useEffect(() => {
    if (seen.current === sessionsUpdatedAt) return
    seen.current = sessionsUpdatedAt
    reloadRail()
  }, [sessionsUpdatedAt])

  useEffect(() => {
    const onClick = (event: MouseEvent) => {
      const target = railSessionTarget(event)
      if (!target) return
      event.preventDefault()
      openRef.current(target)
    }
    document.addEventListener('click', onClick)
    return () => document.removeEventListener('click', onClick)
  }, [])
}
