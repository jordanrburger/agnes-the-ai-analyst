import { useRouteContext } from '@tanstack/react-router'
import { useEffect } from 'react'
import { notificationsApi } from '../features/notifications/api'
import { syncRailBadge } from '../features/notifications/railBadge'

const REFRESH_MS = 60_000

export function useRailUnread(enabled: boolean) {
  const { api } = useRouteContext({ from: '__root__' })
  useEffect(() => {
    if (!enabled) return
    const inbox = notificationsApi(api)
    let inFlight = false
    const refresh = () => {
      if (inFlight || document.visibilityState === 'hidden') return
      inFlight = true
      inbox
        .unreadCount()
        .then((counts) => syncRailBadge(counts))
        .catch(() => undefined)
        .finally(() => {
          inFlight = false
        })
    }
    const restored = (e: PageTransitionEvent) => {
      if (e.persisted) refresh()
    }
    document.addEventListener('visibilitychange', refresh)
    window.addEventListener('focus', refresh)
    window.addEventListener('pageshow', restored)
    const timer = window.setInterval(refresh, REFRESH_MS)
    return () => {
      document.removeEventListener('visibilitychange', refresh)
      window.removeEventListener('focus', refresh)
      window.removeEventListener('pageshow', restored)
      window.clearInterval(timer)
    }
  }, [api, enabled])
}
