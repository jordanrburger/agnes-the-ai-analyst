import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import type { WorkflowsApi } from './api'
import { RUNS_LIST_KEY, RUNS_SUMMARY_KEY } from './keys'
import { filterKey, type RunQuery } from './runsFilter'

export const RUNS_POLL_MS = 10000
export const SUMMARY_POLL_MS = 30000

const PERMANENT = new Set([401, 403, 404])

function pollUnless(error: unknown, interval: number): number | false {
  return error instanceof ApiError && PERMANENT.has(error.status) ? false : interval
}

export function useRuns(
  client: WorkflowsApi,
  artifactId: string,
  enabled: boolean,
  filter: RunQuery | null = null,
) {
  return useQuery({
    queryKey: RUNS_LIST_KEY(artifactId, filterKey(filter)),
    queryFn: () => client.runsPage(artifactId, filter),
    enabled,
    retry: false,
    placeholderData: keepPreviousData,
    refetchInterval: (query) => pollUnless(query.state.error, RUNS_POLL_MS),
  })
}

export function useRunsSummary(
  client: WorkflowsApi,
  artifactId: string,
  enabled: boolean,
  filter: RunQuery,
) {
  return useQuery({
    queryKey: RUNS_SUMMARY_KEY(artifactId, filterKey(filter)),
    queryFn: () => client.runsSummary(artifactId, filter),
    enabled,
    retry: false,
    placeholderData: keepPreviousData,
    refetchInterval: (query) => pollUnless(query.state.error, SUMMARY_POLL_MS),
  })
}
