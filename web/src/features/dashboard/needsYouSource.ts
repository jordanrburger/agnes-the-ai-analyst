import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { notificationsApi } from '../notifications/api'
import { syncRailBadge, type BellCounts } from '../notifications/railBadge'
import { homeDashboardApi, type HomeSummary } from './api'
import { needsYouGroup, type DayGroup, type NeedCounts } from './dayModel'

export const NEEDS_YOU_KEY = ['notifications', 'needs_you'] as const
export const COUNTS_KEY = ['notifications', 'counts'] as const
export const AGENTS_KEY = ['home-dashboard', 'agents'] as const
export const SCHEDULES_KEY = ['home-dashboard', 'schedules'] as const
export const SIGNALS_KEY = ['home-dashboard', 'signals'] as const

export interface NeedsYouTiming {
  staleTime?: number
  refetchInterval?: number
}

export type NeedsYouList = DayGroup & {
  counts: NeedCounts
  agentsFailed?: boolean
  inboxFailed?: boolean
  inboxTotal?: number
  fixing?: number
}

// What waits on you by name: your Inbox rows and your agents. Admin checks and shared admin queues are
// workspace upkeep, shown apart and never counted here.
export function needsYouTotal(group: NeedsYouList, counts: BellCounts | undefined): number {
  if (!counts) return group.counts.agent + group.counts.inbox
  return counts.needs_you + (counts.agents_need_you ?? group.counts.agent)
}

export function useNeedsYou(
  api: ApiClient,
  isAdmin: boolean,
  timing: NeedsYouTiming = {},
  { agentProfiles = true }: { agentProfiles?: boolean } = {},
) {
  const inbox = useMemo(() => notificationsApi(api), [api])
  const home = useMemo(() => homeDashboardApi(api), [api])
  const notifications = useInfiniteQuery({
    queryKey: NEEDS_YOU_KEY,
    queryFn: ({ pageParam }) => inbox.list('needs_you', pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    ...timing,
  })
  const counts = useQuery({ queryKey: COUNTS_KEY, queryFn: inbox.unreadCount, ...timing })
  const agentsOn = agentProfiles
  const agentsOff = !agentProfiles
  const agents = useQuery({ queryKey: AGENTS_KEY, queryFn: home.agents, enabled: agentsOn })
  const schedules = useQuery({
    queryKey: SCHEDULES_KEY,
    queryFn: home.schedules,
    enabled: agentsOn,
  })
  const signals = useQuery({
    queryKey: SIGNALS_KEY,
    queryFn: home.signals,
    enabled: isAdmin,
  })
  const items = useMemo(
    () => notifications.data?.pages.flatMap((page) => page.items),
    [notifications.data],
  )
  const summary: HomeSummary = {
    agents: agentsOff ? [] : agents.isError ? null : agents.data,
    schedules: agentsOff ? [] : schedules.isError ? null : schedules.data,
    connections: undefined,
    inbox: notifications.isError ? [] : items,
    signals: isAdmin && !signals.isError ? signals.data : [],
  }
  const group: NeedsYouList = {
    ...needsYouGroup(summary),
    inboxFailed: notifications.isError,
    inboxTotal: counts.data?.needs_you,
    fixing: counts.data?.needs_fixing ?? undefined,
  }
  const settled = group.state === 'ready' && (!isAdmin || !signals.isPending)
  const total = needsYouTotal(group, counts.data)
  const failed = [notifications, agents, ...(isAdmin ? [signals] : [])].some(
    (query) => query.isError || query.failureCount > 0,
  )
  const bell = counts.data
  const fetchedAt = counts.dataUpdatedAt
  useEffect(() => {
    if (!bell || !settled) return
    syncRailBadge({
      needs_you: total,
      needs_you_new: bell.needs_you_new,
      updates_unread: bell.updates_unread,
    })
  }, [bell, settled, total, fetchedAt])
  return {
    notifications,
    counts,
    summary,
    group,
    total: settled ? total : undefined,
    failed,
    retryAgents: () => {
      if (!agentsOn) return
      void agents.refetch()
      void schedules.refetch()
    },
    retrySchedules: () => {
      if (agentsOn) void schedules.refetch()
    },
    retryInbox: () => {
      void notifications.refetch()
    },
  }
}
