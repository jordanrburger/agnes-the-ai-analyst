import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'

export const DECISION_RIGHTS_KEY = ['decisions', 'rights'] as const

export function useDecisionRights(api: ApiClient, enabled = true) {
  const rights = useQuery({
    queryKey: DECISION_RIGHTS_KEY,
    queryFn: async () => {
      const page = await unwrap(api.GET('/api/decisions', { params: { query: { limit: 1 } } }))
      return {
        everywhere: page.decision_domain_ids === null,
        areas: (page.decision_domains ?? []).map((d) => d.name),
      }
    },
    enabled,
    staleTime: 5 * 60_000,
  })
  const data = rights.data
  return {
    any: data !== undefined && (data.everywhere || data.areas.length > 0),
    canRecordIn: (area: string | null): boolean => {
      if (!data) return false
      if (data.everywhere) return true
      return area === null ? data.areas.length > 0 : data.areas.includes(area)
    },
  }
}
