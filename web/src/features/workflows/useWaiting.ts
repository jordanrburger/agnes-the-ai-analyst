import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef } from 'react'
import type { ApiClient } from '../../api/client'
import { workflowsApi } from './api'
import { APPROVALS_KEY, TASKS_KEY } from './keys'
import { orderWaiting } from './runPick'
import { liveRunsKey } from './runs'
import type { WorkflowRun } from './types'
import { RUNS_POLL_MS } from './useRuns'

export interface Waiting {
  count: number
  runIds: string[]
  perRun: Record<string, number>
  settled: boolean
}

export function useWaiting(
  api: ApiClient,
  id: string,
  enabled: boolean,
  runs:
    | readonly Pick<WorkflowRun, 'id' | 'state' | 'mode' | 'created_at' | 'started_at'>[]
    | undefined,
): Waiting {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const live = runs ? liveRunsKey(runs) : null
  const poll = () => (live ? RUNS_POLL_MS : false)
  const approvals = useQuery({
    queryKey: APPROVALS_KEY(id),
    queryFn: () => client.approvals(id),
    retry: false,
    enabled,
    refetchInterval: poll,
  })
  const tasks = useQuery({
    queryKey: [...TASKS_KEY(id), ''],
    queryFn: () => client.tasks(id, ''),
    retry: false,
    enabled,
    refetchInterval: poll,
  })
  const seen = useRef<string | null>(null)
  useEffect(() => {
    if (live === null) return
    if (seen.current !== null && seen.current !== live) {
      void queryClient.invalidateQueries({ queryKey: APPROVALS_KEY(id) })
      void queryClient.invalidateQueries({ queryKey: TASKS_KEY(id) })
    }
    seen.current = live
  }, [live, id, queryClient])
  return useMemo(() => {
    const items = [...(approvals.data ?? []), ...(tasks.data ?? [])].sort((a, b) =>
      a.created_at < b.created_at ? -1 : 1,
    )
    const runIds = items
      .map((item) => item.run_id)
      .filter((runId): runId is string => typeof runId === 'string' && runId !== '')
    const perRun: Record<string, number> = {}
    for (const runId of runIds) perRun[runId] = (perRun[runId] ?? 0) + 1
    return {
      count: items.length,
      perRun,
      runIds: orderWaiting([...new Set(runIds)], runs),
      settled: !enabled || (!approvals.isPending && !tasks.isPending),
    }
  }, [approvals.data, tasks.data, approvals.isPending, tasks.isPending, enabled, runs])
}
