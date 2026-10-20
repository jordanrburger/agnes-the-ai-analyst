import { useEffect, useState } from 'react'

export const HISTORY_PAINTED_MESSAGE = 'agnes:history-painted'
export const PAINT_GATE_TIMEOUT_MS = 2500

function openedByLink(): boolean {
  const params = new URLSearchParams(window.location.search)
  return (
    params.has('open') &&
    !params.has('section') &&
    !params.has('schedule') &&
    !params.has('drawer') &&
    !params.has('tpl') &&
    !params.has('template') &&
    !params.has('new')
  )
}

export function usePaintGate(): boolean {
  const [open, setOpen] = useState(() => !openedByLink())
  useEffect(() => {
    if (open) return
    const release = () => setOpen(true)
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin) return
      const data: unknown = event.data
      if (
        data &&
        typeof data === 'object' &&
        (data as { type?: unknown }).type === HISTORY_PAINTED_MESSAGE
      )
        release()
    }
    window.addEventListener('message', onMessage)
    const timer = window.setTimeout(release, PAINT_GATE_TIMEOUT_MS)
    return () => {
      window.removeEventListener('message', onMessage)
      window.clearTimeout(timer)
    }
  }, [open])
  return open
}
