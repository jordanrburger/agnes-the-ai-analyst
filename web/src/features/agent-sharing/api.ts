import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { adminAgentsApi } from '../admin-agents/api'
import type { SectionTab } from '../../patterns'
import type { AdminAgentRow } from '../admin-agents/types'
import { shareRequestsOldestFirst } from './requests'
import { requesterDeleted } from '../admin-agents/PendingBlock'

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

/** What the requested group would get through the agent; idle until both ids are known. */
export function useSharePreview(
  client: Client,
  agentId: string | null,
  groupId: string | null | undefined,
  all = false,
) {
  return useQuery({
    queryKey: [...SHARE_QUERY_KEY, 'preview', agentId, groupId, ...(all ? ['all'] : [])],
    queryFn: () => client.sharePreview(agentId ?? '', groupId ?? '', all),
    enabled: agentId !== null && !!groupId,
    retry: false,
  })
}

export function useAgentInstructions(client: Client, agentId: string | null) {
  return useQuery({
    queryKey: [...SHARE_QUERY_KEY, 'instructions', agentId],
    queryFn: () => client.instructions(agentId ?? ''),
    enabled: agentId !== null,
    retry: false,
  })
}

/** The people in the requested group; idle until the strip is opened. */
export function useGroupMembers(
  client: Client,
  groupId: string | null | undefined,
  enabled: boolean,
) {
  return useQuery({
    queryKey: [...SHARE_QUERY_KEY, 'members', groupId],
    queryFn: () => client.groupMembers(groupId ?? ''),
    enabled: enabled && !!groupId,
    retry: false,
  })
}

/** Waiting requests, oldest first, narrowed by *filter*. */
export function useShareRequests(
  rows: readonly AdminAgentRow[] | undefined,
  { agentId, requestedBy }: ShareRequestFilter,
) {
  return useMemo(() => {
    const asker = requestedBy?.trim().toLowerCase()
    const requests = shareRequestsOldestFirst(rows ?? []).filter(
      ({ row, request }) =>
        (!agentId || row.id === agentId) &&
        (!asker ||
          (!requesterDeleted(row, request) &&
            (request.requested_by_email || row.owner_email || '').toLowerCase() === asker)),
    )
    return { requests }
  }, [rows, agentId, requestedBy])
}

/** The section tabs with the number of waiting requests on the Requests tab. */
export function withRequestCount(
  tabs: readonly SectionTab[],
  count: number | null | undefined,
): SectionTab[] {
  return tabs.map((t) => (t.href === '/admin/agents/requests' && count ? { ...t, count } : t))
}
