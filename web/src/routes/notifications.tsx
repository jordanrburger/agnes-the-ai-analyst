import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useRef } from 'react'
import { ApiError } from '../api/errors'
import { useAppToast } from '../components/Toaster'
import { notificationsApi, type NotificationItem } from '../features/notifications/api'
import {
  isUnread,
  notificationCard,
  notificationColumns,
  type CellState,
} from '../features/notifications/columns'
import { activityAt, DAY_GROUPS, dayGroup } from '../features/notifications/format'
import { actionLabel } from '../features/notifications/kinds'
import { LoadMore } from '../features/notifications/LoadMore'
import { MarkUpdatesRead } from '../features/notifications/MarkUpdatesRead'
import { syncRailBadge } from '../features/notifications/railBadge'
import { useNarrow } from '../features/notifications/useNarrow'
import { failureText } from '../features/user-memory/format'
import {
  IndexPage,
  IndexSection,
  RowActions,
  type IndexBodyProps,
  type RowAction,
} from '../patterns'

type Groups = NonNullable<IndexBodyProps<NotificationItem>['groups']>

const NEEDS_YOU = ['notifications', 'needs_you'] as const
const UPDATES = ['notifications', 'updates'] as const
const REFRESH_MS = 60_000

export const Route = createFileRoute('/notifications')({
  component: NotificationsRoute,
})

const UNAVAILABLE =
  'Notifications are not available on this instance: they need the Postgres app-state backend.'

function failedText(error: Error): string {
  return error instanceof ApiError && error.status === 501
    ? UNAVAILABLE
    : 'Failed to load notifications: ' + failureText(error)
}

function seenKey(item: NotificationItem): string {
  return `${item.id}:${item.created_at}`
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`
}

function NotificationsRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => notificationsApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()
  const narrow = useNarrow()

  const seen = useRef<Set<string>>(new Set())

  const needsYou = useInfiniteQuery({
    queryKey: NEEDS_YOU,
    queryFn: ({ pageParam }) => client.list('needs_you', pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchInterval: REFRESH_MS,
  })
  const updates = useInfiniteQuery({
    queryKey: UPDATES,
    queryFn: ({ pageParam }) => client.list('updates', pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchInterval: REFRESH_MS,
  })

  const refreshedAt = Math.max(needsYou.dataUpdatedAt, updates.dataUpdatedAt)
  const now = useMemo(() => (refreshedAt ? new Date(refreshedAt) : new Date()), [refreshedAt])

  const refreshBadge = async () => {
    try {
      syncRailBadge(await client.unreadCount())
    } catch {
      return
    }
  }
  const fail = (e: Error) => toast(failureText(e), 'error')

  const needsItems = useMemo(
    () => needsYou.data?.pages.flatMap((page) => page.items),
    [needsYou.data],
  )
  useEffect(() => {
    const fresh = (needsItems ?? []).filter(
      (item) => isUnread(item) && !seen.current.has(seenKey(item)),
    )
    if (fresh.length === 0) return
    fresh.forEach((item) => seen.current.add(seenKey(item)))
    client
      .markAllRead('needs_you')
      .then(() => client.unreadCount())
      .then(syncRailBadge)
      .catch(() => undefined)
  }, [needsItems, client])

  useEffect(() => {
    const resync = () => {
      if (document.visibilityState === 'hidden') return
      void refreshBadge()
      void queryClient.invalidateQueries({ queryKey: ['notifications'] })
    }
    window.addEventListener('focus', resync)
    window.addEventListener('pageshow', resync)
    document.addEventListener('visibilitychange', resync)
    return () => {
      window.removeEventListener('focus', resync)
      window.removeEventListener('pageshow', resync)
      document.removeEventListener('visibilitychange', resync)
    }
  })

  const open = useMutation({
    mutationFn: async (item: NotificationItem) => {
      if (!item.read_at) await client.markRead(item.id)
      return item
    },
    onSuccess: (item) => {
      if (item.url) window.location.assign(item.url)
    },
    onError: fail,
  })
  const markRead = useMutation({
    mutationFn: (item: NotificationItem) => client.markRead(item.id),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['notifications'] })
      await refreshBadge()
      toast('Marked as read', 'success')
    },
    onError: fail,
  })
  const markUpdates = useMutation({
    mutationFn: () => client.markAllRead('updates'),
    onSuccess: async ({ marked }) => {
      await queryClient.invalidateQueries({ queryKey: UPDATES })
      await refreshBadge()
      toast(
        marked ? `Marked ${plural(marked, 'update', 'updates')} as read` : 'No unread updates',
        'success',
      )
    },
    onError: fail,
  })

  const cellState: CellState = {
    isNew: (item) => seen.current.has(seenKey(item)) || isUnread(item),
  }
  const columns = notificationColumns(now, cellState)
  const groupedState: CellState = { ...cellState, hideLabel: (item) => item.kind === 'admin_queue' }
  const needsColumns = notificationColumns(now, groupedState)
  const needsCard = notificationCard(now, groupedState)
  const card = notificationCard(now, cellState)
  const view = narrow ? ('cards' as const) : ('table' as const)

  const actionsFor = (item: NotificationItem): RowAction[] => {
    const pending = open.isPending && open.variables?.id === item.id
    if (item.url) {
      const label = actionLabel(item.kind, item.needs_you ?? false)
      return [
        {
          label,
          tone: item.needs_you ? 'primary' : undefined,
          disabled: pending,
          ariaLabel: `${label}: ${item.title}`,
          onClick: () => open.mutate(item),
        },
      ]
    }
    if (isUnread(item))
      return [
        {
          label: 'Mark as read',
          ariaLabel: `Mark as read: ${item.title}`,
          disabled: markRead.isPending && markRead.variables?.id === item.id,
          onClick: () => markRead.mutate(item),
        },
      ]
    return []
  }
  const activate = (item: NotificationItem) => {
    if (item.url) open.mutate(item)
  }

  const needsRows = needsItems ?? []
  const adminRows = needsRows.filter((item) => item.kind === 'admin_queue')
  const ownRows = needsRows.filter((item) => item.kind !== 'admin_queue')
  const needsGroups: Groups | undefined =
    adminRows.length > 0
      ? [
          { key: 'admin', label: 'Admin queues', rows: adminRows },
          ...(ownRows.length > 0 ? [{ key: 'own', label: 'Your work', rows: ownRows }] : []),
        ]
      : undefined

  const updateRows = updates.data?.pages.flatMap((page) => page.items) ?? []
  const updateGroups: Groups = DAY_GROUPS.map((label) => ({
    key: label,
    label,
    rows: updateRows.filter((item) => dayGroup(activityAt(item), now) === label),
  })).filter((group) => group.rows.length > 0)

  const body = {
    columns,
    rowKey: (item: NotificationItem) => item.id,
    rowActions: (item: NotificationItem) => <RowActions actions={actionsFor(item)} />,
    onRowActivate: activate,
    view,
    card,
  }

  return (
    <IndexPage
      header={{
        eyebrow: 'Account',
        title: 'Notifications',
        subtitle: 'Work waiting on you first, then everything else. Kept for 90 days.',
      }}
      sections={
        <>
          <IndexSection
            title="Needs you"
            meta={
              needsYou.data
                ? needsYou.hasNextPage
                  ? `${needsRows.length}+ items`
                  : plural(needsRows.length, 'item', 'items')
                : undefined
            }
            query={{
              data: needsItems,
              isPending: needsYou.isPending,
              isError: needsYou.isError,
              error: needsYou.error,
            }}
            body={{
              ...body,
              ...(needsGroups ? { columns: needsColumns, card: needsCard } : {}),
              groups: needsGroups,
              messages: {
                loading: 'Loading what needs you…',
                empty: 'Nothing needs you right now.',
                failed: needsYou.error ? failedText(needsYou.error) : undefined,
              },
              footer: needsYou.hasNextPage ? (
                <LoadMore
                  busy={needsYou.isFetchingNextPage}
                  onClick={() => void needsYou.fetchNextPage()}
                />
              ) : undefined,
            }}
          />
          <IndexSection
            title="Updates"
            actions={
              updates.isError ? undefined : (
                <MarkUpdatesRead
                  busy={markUpdates.isPending}
                  onClick={() => markUpdates.mutate()}
                />
              )
            }
            query={{
              data: updates.data ? updateRows : undefined,
              isPending: updates.isPending,
              isError: updates.isError,
              error: updates.error,
            }}
            body={{
              ...body,
              groups: updateGroups,
              messages: {
                loading: 'Loading updates…',
                empty:
                  'No updates yet. When someone mentions you, shares something with you or your work changes, it appears here.',
                failed: updates.error ? failedText(updates.error) : undefined,
              },
              footer: updates.hasNextPage ? (
                <LoadMore
                  busy={updates.isFetchingNextPage}
                  onClick={() => void updates.fetchNextPage()}
                />
              ) : undefined,
            }}
          />
        </>
      }
    />
  )
}
