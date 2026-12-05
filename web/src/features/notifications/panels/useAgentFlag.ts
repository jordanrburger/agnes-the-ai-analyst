import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../../api/client'
import { unwrap } from '../../../api/errors'
import { guardOn } from '../../../bootstrap'

export const AGENT_FLAG_QUERY_KEY = (flagId: string) => ['agent-flag', flagId] as const
export const OPEN_AGENT_FLAGS_QUERY_KEY = ['agent-flags', 'open'] as const

export function useAgentFlag(
  api: ApiClient,
  flagId: string | null,
  options: { refetchInterval?: number } = {},
) {
  const queryClient = useQueryClient()
  return useQuery({
    queryKey: AGENT_FLAG_QUERY_KEY(flagId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/agent-flags/{flag_id}', { params: { path: { flag_id: flagId ?? '' } } }),
      ),
    enabled: Boolean(flagId),
    retry: false,
    // A row the open-flags list already holds needs no request of its own.
    initialData: () =>
      queryClient
        .getQueryData<{ data: { id: string }[] }>(OPEN_AGENT_FLAGS_QUERY_KEY)
        ?.data.find((flag) => flag.id === flagId) as never,
    initialDataUpdatedAt: () =>
      queryClient.getQueryState(OPEN_AGENT_FLAGS_QUERY_KEY)?.dataUpdatedAt,
    staleTime: 30_000,
    refetchInterval: options.refetchInterval,
  })
}

/** The person's open flags, fetched once so lists can sort blockers first and mark them. */
export function useOpenAgentFlags(api: ApiClient, enabled = true) {
  return useQuery({
    queryKey: OPEN_AGENT_FLAGS_QUERY_KEY,
    queryFn: () =>
      unwrap(api.GET('/api/v1/agent-flags', { params: { query: { state: 'open', limit: 200 } } })),
    enabled: enabled && guardOn('agent_flags'),
    retry: false,
    staleTime: 30_000,
    select: (body) => new Map(body.data.map((flag) => [flag.id, flag])),
  })
}
