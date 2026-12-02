import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../../api/client'
import { unwrap } from '../../../api/errors'

export const AGENT_FLAG_QUERY_KEY = (flagId: string) => ['agent-flag', flagId] as const

export function useAgentFlag(api: ApiClient, flagId: string | null) {
  return useQuery({
    queryKey: AGENT_FLAG_QUERY_KEY(flagId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/agent-flags/{flag_id}', { params: { path: { flag_id: flagId ?? '' } } }),
      ),
    enabled: Boolean(flagId),
    retry: false,
  })
}
