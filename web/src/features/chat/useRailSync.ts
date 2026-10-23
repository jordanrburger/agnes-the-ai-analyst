import { useEffect, useRef } from 'react'
import {
  markRailActive,
  RAIL_CHANGE_EVENT,
  railChange,
  railTarget,
  reloadRail,
  type RailChange,
} from './railBridge'

export const useRailSync = ({
  chatId,
  sessionsUpdatedAt,
  onOpen,
  onNewChat,
  onChange,
}: {
  chatId: string | null
  sessionsUpdatedAt: number
  onOpen: (chatId: string) => void
  onNewChat: () => void
  onChange: (change: RailChange) => void
}) => {
  const changeRef = useRef(onChange)
  const openRef = useRef(onOpen)
  const newRef = useRef(onNewChat)
  const seen = useRef(sessionsUpdatedAt)

  useEffect(() => {
    openRef.current = onOpen
    newRef.current = onNewChat
    changeRef.current = onChange
  })

  useEffect(() => {
    const listener = (event: Event) => {
      const change = railChange(event)
      if (change) changeRef.current(change)
    }
    document.addEventListener(RAIL_CHANGE_EVENT, listener)
    return () => document.removeEventListener(RAIL_CHANGE_EVENT, listener)
  }, [])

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
      const target = railTarget(event)
      if (!target) return
      event.preventDefault()
      if (target.kind === 'new') newRef.current()
      else openRef.current(target.chatId)
    }
    document.addEventListener('click', onClick)
    return () => document.removeEventListener('click', onClick)
  }, [])
}
