import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import type { AgentAccessTrust } from '../data-app-detail/types'

export type AppTrust = components['schemas']['AppTrustOut']

export const TRUST_RECHECK_MS = 5 * 60_000

export function trustPeriod(
  trust: AgentAccessTrust | null | undefined,
  params: Record<string, string> | undefined,
): string | null {
  const raw = trust?.month_parameter ? params?.[trust.month_parameter] : undefined
  const match = /^(\d{4})-?(\d{2})$/.exec(raw ?? '')
  if (!match || Number(match[2]) < 1 || Number(match[2]) > 12) return null
  return `${match[1]}-${match[2]}`
}

export function trustCovers(
  trust: AgentAccessTrust | null | undefined,
  tab: string | null,
): boolean {
  return !!trust && tab !== null && trust.tabs.includes(tab)
}

export function useAppTrust(
  api: ApiClient,
  slug: string,
  tab: string | null,
  period: string | null,
  enabled: boolean,
) {
  return useQuery({
    queryKey: ['app-trust', slug, tab, period],
    enabled,
    retry: false,
    staleTime: 60_000,
    refetchInterval: TRUST_RECHECK_MS,
    refetchOnWindowFocus: true,
    queryFn: async (): Promise<AppTrust | null> => {
      try {
        return await unwrap(
          api.GET('/api/data-apps/{slug}/trust', {
            params: {
              path: { slug },
              query: { ...(period ? { period } : {}), ...(tab ? { tab } : {}) },
            },
          }),
        )
      } catch {
        return null
      }
    },
  })
}
