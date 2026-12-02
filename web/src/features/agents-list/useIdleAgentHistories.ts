import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import type { ApiClient } from '../../api/client'
import { historyKey, prefetchMainHistory } from '../chat/historyCache'
import { whenIdle } from '../chat/useIdlePrefetch'

const SETTLE_MS = 1500
const MAX_AGENTS = 8

export const useIdleAgentHistories = (
  api: ApiClient,
  sessions: readonly string[],
  openSession: string | undefined,
  ready: boolean,
) => {
  const queryClient = useQueryClient()
  const spent = useRef(new Set<string>())
  const queued = sessions.filter((id) => id !== openSession).join(',')

  useEffect(() => {
    if (!ready || !queued) return
    const queue = queued.split(',')
    let stopped = false
    let cancel = () => {}
    const resume = () => {
      if (document.hidden) return
      document.removeEventListener('visibilitychange', resume)
      cancel = whenIdle(step)
    }
    const step = () => {
      if (stopped) return
      if (document.hidden) {
        document.addEventListener('visibilitychange', resume)
        return
      }
      if (spent.current.size >= MAX_AGENTS) return
      const next = queue.shift()
      if (!next) return
      if (spent.current.has(next) || queryClient.getQueryData(historyKey(next)) !== undefined) {
        cancel = whenIdle(step)
        return
      }
      spent.current.add(next)
      void prefetchMainHistory(queryClient, api, next).finally(() => {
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
      document.removeEventListener('visibilitychange', resume)
    }
  }, [api, queryClient, queued, ready])
}
