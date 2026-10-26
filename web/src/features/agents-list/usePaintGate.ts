import { useRouterState } from '@tanstack/react-router'
import { useEffect, useRef, useState } from 'react'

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

function destination(pathname: string, search: string): string {
  const params = new URLSearchParams(search)
  const rest = [...params.keys()].filter((k) => k !== 'open' && k !== 'session' && k !== 'ask')
  return `${pathname}|${params.get('open')}|${rest.join(',')}`
}

export function usePaintGate(): boolean {
  const [open, setOpen] = useState(() => !openedByLink())
  const original = useRef(destination(window.location.pathname, window.location.search))
  const current = useRouterState({
    select: (state) => destination(state.location.pathname, state.location.searchStr),
  })
  useEffect(() => {
    if (current !== original.current) setOpen(true)
  }, [current])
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
