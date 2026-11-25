import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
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
  const queued = sessions
    .filter((id) => id !== openSession)
    .slice(0, MAX_AGENTS)
    .join(',')

  useEffect(() => {
    if (!ready || !queued) return
    const queue = queued.split(',')
    let stopped = false
    let cancel = () => {}
    const step = () => {
      if (stopped || document.hidden) return
      const next = queue.shift()
      if (!next) return
      if (queryClient.getQueryData(historyKey(next)) !== undefined) {
        cancel = whenIdle(step)
        return
      }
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
    }
  }, [api, queryClient, queued, ready])
}
