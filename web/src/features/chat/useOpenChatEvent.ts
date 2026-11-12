import { useEffect, useRef } from 'react'

export const OPEN_CHAT_EVENT = 'agnes:open-chat'

const chatIdOf = (event: Event): string | null => {
  if (!(event instanceof CustomEvent)) return null
  const detail: unknown = event.detail
  if (typeof detail !== 'object' || detail === null || !('id' in detail)) return null
  return typeof detail.id === 'string' && detail.id ? detail.id : null
}

export const useOpenChatEvent = (onOpen: (id: string) => void) => {
  const latest = useRef(onOpen)
  latest.current = onOpen
  useEffect(() => {
    const listener = (event: Event) => {
      const id = chatIdOf(event)
      if (!id) return
      event.preventDefault()
      latest.current(id)
    }
    document.addEventListener(OPEN_CHAT_EVENT, listener)
    return () => document.removeEventListener(OPEN_CHAT_EVENT, listener)
  }, [])
}
