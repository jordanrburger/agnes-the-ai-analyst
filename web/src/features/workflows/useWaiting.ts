import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { workflowsApi } from './api'
import { APPROVALS_KEY, TASKS_KEY } from './keys'

export function useWaiting(api: ApiClient, id: string, enabled: boolean): number {
  const client = useMemo(() => workflowsApi(api), [api])
  const approvals = useQuery({
    queryKey: APPROVALS_KEY(id),
    queryFn: () => client.approvals(id),
    retry: false,
    enabled,
  })
  const tasks = useQuery({
    queryKey: [...TASKS_KEY(id), ''],
    queryFn: () => client.tasks(id, ''),
    retry: false,
    enabled,
  })
  return (approvals.data?.length ?? 0) + (tasks.data?.length ?? 0)
}
