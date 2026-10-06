import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { ApiError } from '../api/errors'
import { useAppToast } from '../components/Toaster'
import {
  notificationsApi,
  type NotificationItem,
  type NotificationPage,
} from '../features/notifications/api'
import { isHandled, isUnread, notificationColumns } from '../features/notifications/columns'
import { LoadMore } from '../features/notifications/LoadMore'
import { syncRailBadge } from '../features/notifications/railBadge'
import { failureText } from '../features/user-memory/format'
import { IndexPage, RowActions, type RowAction } from '../patterns'

const KEY = ['notifications'] as const

export const Route = createFileRoute('/notifications')({
  component: NotificationsRoute,
})

type Pages = { pages: NotificationPage[]; pageParams: (string | undefined)[] }

const UNAVAILABLE =
  'Notifications are not available on this instance: they need the Postgres app-state backend.'

function failedText(error: Error): string {
  return error instanceof ApiError && error.status === 501
    ? UNAVAILABLE
    : 'Failed to load notifications: ' + failureText(error)
}

function NotificationsRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => notificationsApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()
  const now = useMemo(() => new Date(), [])

  const list = useInfiniteQuery({
    queryKey: KEY,
    queryFn: ({ pageParam }) => client.list(pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  })

  const refreshBadge = async () => {
    try {
      syncRailBadge(await client.unreadCount())
    } catch {
      return
    }
  }
  const fail = (e: Error) => toast(failureText(e), 'error')

  useEffect(() => {
    const resync = () => {
      if (document.visibilityState === 'hidden') return
      void refreshBadge()
      void queryClient.invalidateQueries({ queryKey: KEY })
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

  const markLocally = (id: string) =>
    queryClient.setQueryData<Pages>(KEY, (prev) =>
      prev
        ? {
            ...prev,
            pages: prev.pages.map((page) => ({
              ...page,
              items: page.items.map((item) =>
                item.id === id && !item.read_at
                  ? { ...item, read_at: new Date().toISOString() }
                  : item,
              ),
            })),
          }
        : prev,
    )

  const markRead = useMutation({
    mutationFn: (item: NotificationItem) => client.markRead(item.id),
    onSuccess: async (_res, item) => {
      markLocally(item.id)
      await refreshBadge()
    },
    onError: fail,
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
  const markAll = useMutation({
    mutationFn: () => client.markAllRead(),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: KEY })
      await refreshBadge()
    },
    onError: fail,
  })

  const items = list.data?.pages.flatMap((page) => page.items)
  const busy = markRead.isPending || open.isPending || markAll.isPending

  const actionsFor = (item: NotificationItem): RowAction[] => {
    if (item.url)
      return [
        {
          label: 'Open',
          tone: isHandled(item) ? undefined : 'primary',
          disabled: busy,
          onClick: () => open.mutate(item),
        },
      ]
    if (isUnread(item))
      return [{ label: 'Mark as read', disabled: busy, onClick: () => markRead.mutate(item) }]
    return []
  }

  return (
    <IndexPage
      header={{
        eyebrow: 'Account',
        title: 'Notifications',
        subtitle: 'What happened, why you got it, and where to act. Kept for 90 days.',
      }}
      query={{ data: items, isPending: list.isPending, isError: list.isError, error: list.error }}
      primaryAction={
        list.isError ? undefined : { label: 'Mark all as read', onClick: () => markAll.mutate() }
      }
      body={{
        columns: notificationColumns(now),
        rowKey: (item) => item.id,
        rowActions: (item) => <RowActions actions={actionsFor(item)} />,
        messages: {
          loading: 'Loading notifications…',
          empty:
            'No notifications yet. When someone asks for access, mentions you or a schedule needs you, it appears here.',
          failed: list.error ? failedText(list.error) : undefined,
        },
        footer: list.hasNextPage ? (
          <LoadMore busy={list.isFetchingNextPage} onClick={() => void list.fetchNextPage()} />
        ) : undefined,
      }}
    />
  )
}
