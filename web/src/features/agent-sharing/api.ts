import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { adminAgentsApi } from '../admin-agents/api'
import type { AdminAgentRow } from '../admin-agents/types'
import { requestsByAgent, shareRequestsOldestFirst } from './RequestCard'

/** Shares the agents inventory's key prefix, so a decision made on the Requests
    tab, in the side panel or in the inventory refreshes all of them at once. */
export const SHARE_QUERY_KEY = ['admin-agents'] as const

export interface ShareRequestFilter {
  /** Only requests about this agent. */
  agentId?: string
  /** Only requests asked by this person (email, case-insensitive). */
  requestedBy?: string
}

type Client = ReturnType<typeof adminAgentsApi>

/** The agents inventory (it carries each agent's waiting requests). */
export function useAgentInventory(client: Client) {
  return useQuery({ queryKey: SHARE_QUERY_KEY, queryFn: client.list })
}

/** The sharing history of the open agent; idle while none is open. */
export function useAgentSharingHistory(client: Client, agentId: string | null) {
  return useQuery({
    queryKey: [...SHARE_QUERY_KEY, 'history', agentId],
    queryFn: () => client.history(agentId ?? ''),
    enabled: agentId !== null,
  })
}

/** Waiting requests, oldest first, narrowed by *filter* and grouped by agent. */
export function useShareRequests(
  rows: readonly AdminAgentRow[] | undefined,
  { agentId, requestedBy }: ShareRequestFilter,
) {
  return useMemo(() => {
    const asker = requestedBy?.trim().toLowerCase()
    const requests = shareRequestsOldestFirst(rows ?? []).filter(
      ({ row, request }) =>
        (!agentId || row.id === agentId) &&
        (!asker || (request.requested_by_email || row.owner_email || '').toLowerCase() === asker),
    )
    return { requests, groups: requestsByAgent(requests) }
  }, [rows, agentId, requestedBy])
}
