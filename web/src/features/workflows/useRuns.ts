import { useQuery } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import type { WorkflowsApi } from './api'
import { RUNS_KEY } from './keys'

export const RUNS_POLL_MS = 10000

const PERMANENT = new Set([401, 403, 404])

export function useRuns(client: WorkflowsApi, artifactId: string, enabled: boolean) {
  return useQuery({
    queryKey: RUNS_KEY(artifactId),
    queryFn: () => client.runsPage(artifactId),
    enabled,
    retry: false,
    refetchInterval: (query) => {
      const error = query.state.error
      return error instanceof ApiError && PERMANENT.has(error.status) ? false : RUNS_POLL_MS
    },
  })
}
