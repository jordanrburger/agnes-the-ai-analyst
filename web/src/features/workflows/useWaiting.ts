import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef } from 'react'
import type { ApiClient } from '../../api/client'
import { workflowsApi } from './api'
import { APPROVALS_KEY, TASKS_KEY } from './keys'
import { liveRunsKey } from './runs'
import type { WorkflowRun } from './types'
import { RUNS_POLL_MS } from './useRuns'

export function useWaiting(
  api: ApiClient,
  id: string,
  enabled: boolean,
  runs: readonly Pick<WorkflowRun, 'id' | 'state'>[] | undefined,
): number {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const live = runs ? liveRunsKey(runs) : null
  const poll = (query: { state: { status: string } }) =>
    live && query.state.status !== 'error' ? RUNS_POLL_MS : false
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
  return (approvals.data?.length ?? 0) + (tasks.data?.length ?? 0)
}
