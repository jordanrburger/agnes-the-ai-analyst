import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useSyncExternalStore } from 'react'
import type { ApiClient } from '../../api/client'
import { workflowsApi } from './api'

const EMPTY: ReadonlySet<string> = new Set()
let current: ReadonlySet<string> = EMPTY
const listeners = new Set<() => void>()

function publish(next: ReadonlySet<string>): void {
  const same = next.size === current.size && [...next].every((id) => current.has(id))
  if (same) return
  current = next
  listeners.forEach((listener) => listener())
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function useWaitingRunIds(): ReadonlySet<string> {
  return useSyncExternalStore(
    subscribe,
    () => current,
    () => EMPTY,
  )
}

export const WAITING_RUNS_KEY = ['workflows', 'waiting-runs'] as const

export function useLoadWaitingRuns(api: ApiClient, enabled: boolean): void {
  const client = useMemo(() => workflowsApi(api), [api])
  const found = useQuery({
    queryKey: WAITING_RUNS_KEY,
    enabled,
    retry: false,
    staleTime: 30_000,
    queryFn: async () => {
      const [approvals, tasks] = await Promise.all([client.approvals(), client.tasks()])
      const ids = [...approvals, ...tasks]
        .map((item) => item.run_id)
        .filter((id): id is string => typeof id === 'string' && id !== '')
      return [...new Set(ids)]
    },
  })
  const data = found.data
  useEffect(() => {
    publish(data ? new Set(data) : EMPTY)
  }, [data])
}
