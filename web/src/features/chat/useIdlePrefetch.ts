import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { readsNewestFirst, type ChatApi, type SessionRow } from './api'

const SETTLE_MS = 2000
const IDLE_TIMEOUT_MS = 3000
const MAX_SESSIONS = 8
const FRESH_MS = 15_000

export const whenIdle = (fn: () => void) => {
  if (typeof requestIdleCallback === 'function') {
    const handle = requestIdleCallback(fn, { timeout: IDLE_TIMEOUT_MS })
    return () => cancelIdleCallback(handle)
  }
  const timer = setTimeout(fn, 100)
  return () => clearTimeout(timer)
}

const byRecency = (a: SessionRow, b: SessionRow) =>
  (b.last_message_at ?? '').localeCompare(a.last_message_at ?? '')

export const useIdlePrefetch = ({
  client,
  chatId,
  sessions,
  ready,
  quiet,
}: {
  client: ChatApi
  chatId: string | null
  sessions: readonly SessionRow[] | undefined
  ready: boolean
  quiet: () => boolean
}) => {
  const queryClient = useQueryClient()
  const live = useRef(quiet)
  useEffect(() => {
    live.current = quiet
  })

  useEffect(() => {
    if (!ready || !sessions) return
    const queue = [...sessions]
      .filter((s) => s.id !== chatId && (s.message_count ?? 1) > 0)
      .sort(byRecency)
      .slice(0, MAX_SESSIONS)
    let cancel = () => {}
    let stopped = false
    const step = () => {
      const next = queue.shift()
      if (stopped || !next || document.hidden || !live.current()) return
      void queryClient
        .prefetchQuery({
          queryKey: ['chat', 'history', next.id],
          queryFn: () => client.messages(next.id, readsNewestFirst(next)),
          staleTime: FRESH_MS,
        })
        .finally(() => {
          if (!stopped) cancel = whenIdle(step)
        })
    }
    const timer = setTimeout(() => {
      cancel = whenIdle(step)
    }, SETTLE_MS)
    return () => {
      stopped = true
      clearTimeout(timer)
      cancel()
    }
  }, [client, chatId, sessions, ready, queryClient])
}
