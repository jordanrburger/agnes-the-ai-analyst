import { useRouterState } from '@tanstack/react-router'
import { useCallback, useEffect, useRef, useState } from 'react'
import { releasePaint } from '../../chrome/history/sessionStatus'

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

export function usePaintGate(): { open: boolean; release: () => void } {
  const [open, setOpen] = useState(() => !openedByLink())
  const original = useRef(destination(window.location.pathname, window.location.search))
  const current = useRouterState({
    select: (state) => destination(state.location.pathname, state.location.searchStr),
  })
  const release = useCallback(() => {
    setOpen(true)
    releasePaint()
  }, [])
  useEffect(() => {
    if (current !== original.current) setOpen(true)
  }, [current])
  useEffect(() => {
    if (open) return
    const timer = window.setTimeout(release, PAINT_GATE_TIMEOUT_MS)
    return () => window.clearTimeout(timer)
  }, [open, release])
  return { open, release }
}
