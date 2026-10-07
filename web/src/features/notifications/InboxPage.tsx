import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, type CSSProperties } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { useAppToast } from '../../components/Toaster'
import type { ServerRoute } from '../../routePattern'
import {
  FacetChips,
  FacetFilter,
  FilterTabs,
  PageHeader,
  StateView,
  useFacetMenu,
  type Facet,
  type FacetSelection,
} from '../../patterns'
import { failureText } from '../user-memory/format'
import { notificationsApi, type NotificationItem } from './api'
import { isUnread, type CellState } from './state'
import { activityAt, DAY_GROUPS, dayGroup } from './format'
import { InboxList, type InboxGroup } from './InboxList'
import { InboxPane } from './InboxPane'
import { paneContent } from './paneContent'
import { typesOf, withTypes, type InboxSearch, type InboxTab } from './inboxSearch'
import { kindStyle } from './kinds'
import { LoadMore } from './LoadMore'
import { MarkUpdatesRead } from './MarkUpdatesRead'
import { syncRailBadge } from './railBadge'
import { useInboxKeys } from './useInboxKeys'
import { useNarrow } from './useNarrow'

const NEEDS_YOU = ['notifications', 'needs_you'] as const
const UPDATES = ['notifications', 'updates'] as const
const COUNTS = ['notifications', 'counts'] as const
const REFRESH_MS = 60_000
const TYPE_FACET: Facet<NotificationItem> = {
  key: 'type',
  label: 'Type',
  values: (item) => [kindStyle(item.kind).label],
}

const UNAVAILABLE =
  'The Inbox is not available on this instance: it needs the Postgres app-state backend.'

const SPLIT_STYLE: CSSProperties = { display: 'flex', alignItems: 'flex-start', minHeight: '100%' }
const LIST_OPEN_STYLE: CSSProperties = { flex: '0 0 26rem', maxWidth: '26rem', minWidth: 0 }
const LIST_ALONE_STYLE: CSSProperties = { flex: '1 1 auto', maxWidth: '60rem', minWidth: 0 }
const PANE_STYLE: CSSProperties = {
  flex: '1 1 auto',
  minWidth: 0,
  position: 'sticky',
  top: 0,
  height: '100dvh',
}

function failedText(error: Error): string {
  return error instanceof ApiError && error.status === 501
    ? UNAVAILABLE
    : 'Failed to load the Inbox: ' + failureText(error)
}

function seenKey(item: NotificationItem): string {
  return `${item.id}:${item.created_at}`
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`
}

export interface InboxPageProps {
  api: ApiClient
  routes: ServerRoute[]
  search: InboxSearch
  onSearch: (next: InboxSearch, replace?: boolean) => void
  onLeave: (href: string) => void
}

export function InboxPage({ api, routes, search, onSearch, onLeave }: InboxPageProps) {
  const client = useMemo(() => notificationsApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()
  const narrow = useNarrow()
  const now = useMemo(() => new Date(), [])
  const seen = useRef<Set<string>>(new Set())
  const rows = useRef<Map<string, HTMLAnchorElement>>(new Map())
  const tab: InboxTab = search.tab ?? 'needs_you'
  const openId = search.item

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
  const counts = useQuery({
    queryKey: COUNTS,
    queryFn: async () => {
      const latest = await client.unreadCount()
      syncRailBadge(latest)
      return latest
    },
    refetchInterval: REFRESH_MS,
  })
  const refetchCounts = counts.refetch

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
      .then(() => refetchCounts())
      .catch(() => undefined)
  }, [needsItems, client, refetchCounts])

  useEffect(() => {
    const resync = () => {
      if (document.visibilityState === 'hidden') return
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
  }, [queryClient])

  const markRead = useMutation({
    mutationFn: (item: NotificationItem) => client.markRead(item.id),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['notifications'] })
    },
    onError: fail,
  })
  const markReadNow = markRead.mutate
  const openPage = useMutation({
    mutationFn: async ({ item, href }: { item: NotificationItem; href: string }) => {
      if (!item.read_at) await client.markRead(item.id)
      return href
    },
    onSuccess: (href) => window.location.assign(href),
    onError: fail,
  })
  const markUpdates = useMutation({
    mutationFn: () => client.markAllRead('updates'),
    onSuccess: async ({ marked }) => {
      await queryClient.invalidateQueries({ queryKey: ['notifications'] })
      toast(
        marked ? `Marked ${plural(marked, 'update', 'updates')} as read` : 'No unread updates',
        'success',
      )
    },
    onError: fail,
  })

  const needsRows = useMemo(() => needsItems ?? [], [needsItems])
  const updateRows = useMemo(
    () => updates.data?.pages.flatMap((page) => page.items) ?? [],
    [updates.data],
  )

  const types = typesOf(search)
  const typeKey = types.join(',')
  const tabRows = tab === 'updates' ? updateRows : needsRows
  const shown = useMemo(() => {
    const wanted = typeKey ? typeKey.split(',') : []
    return wanted.length
      ? tabRows.filter((item) => wanted.includes(kindStyle(item.kind).label))
      : tabRows
  }, [tabRows, typeKey])

  const groups: InboxGroup[] = useMemo(() => {
    if (tab === 'updates')
      return DAY_GROUPS.map((label) => ({
        key: label,
        label,
        rows: shown.filter((item) => dayGroup(activityAt(item), now) === label),
      })).filter((group) => group.rows.length > 0)
    const admin = shown.filter((item) => item.kind === 'admin_queue')
    const own = shown.filter((item) => item.kind !== 'admin_queue')
    if (admin.length === 0) return own.length ? [{ key: 'own', label: null, rows: own }] : []
    return [
      { key: 'admin', label: 'Admin queues', rows: admin },
      ...(own.length ? [{ key: 'own', label: 'Your work', rows: own }] : []),
    ]
  }, [tab, shown, now])

  const order = useMemo(() => groups.flatMap((group) => group.rows), [groups])
  const selected = openId
    ? (needsRows.find((item) => item.id === openId) ??
      updateRows.find((item) => item.id === openId))
    : undefined

  const open = useCallback(
    (item: NotificationItem, replace = false) => {
      onSearch({ ...search, item: item.id }, replace)
      if (!item.read_at) markReadNow(item)
    },
    [onSearch, search, markReadNow],
  )
  const close = useCallback(() => {
    const id = openId
    const rest = { ...search }
    delete rest.item
    onSearch(rest, false)
    if (id) setTimeout(() => rows.current.get(id)?.focus(), 0)
  }, [onSearch, search, openId])

  useInboxKeys({ order, openId, rows: rows.current, open, close })

  const setTab = (value: string) => onSearch(value === 'updates' ? { tab: 'updates' } : {}, false)
  const menu = useFacetMenu()
  const selection: FacetSelection = { type: types }
  const setSelection = (next: FacetSelection) => onSearch(withTypes(search, next.type ?? []), true)

  const query = tab === 'updates' ? updates : needsYou
  const listError = query.error
  const cellState: CellState = {
    isNew: (item) => seen.current.has(seenKey(item)) || isUnread(item),
    hideLabel: (item) => tab === 'needs_you' && item.kind === 'admin_queue',
  }

  const listBody = query.isPending ? (
    <StateView
      state="loading"
      message={tab === 'updates' ? 'Loading updates…' : 'Loading what needs you…'}
    />
  ) : listError ? (
    <StateView state="failed" message={failedText(listError)} />
  ) : order.length === 0 && types.length > 0 ? (
    <StateView
      state="nothing_found"
      message={`Nothing of type ${types.join(' or ')} in ${tab === 'updates' ? 'Updates' : 'Needs you'}.`}
    />
  ) : order.length === 0 ? (
    <StateView
      state="empty"
      message={
        tab === 'updates'
          ? 'No updates yet. When someone mentions you, shares something with you or your work changes, it appears here.'
          : 'Nothing needs you right now.'
      }
    />
  ) : (
    <InboxList
      search={search}
      groups={groups}
      openId={openId}
      state={cellState}
      now={now}
      onOpen={(item) => open(item)}
      rowRef={(id, el) => {
        if (el) rows.current.set(id, el)
        else rows.current.delete(id)
      }}
      footer={
        query.hasNextPage ? (
          <LoadMore busy={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()} />
        ) : undefined
      }
    />
  )

  const updatesUnread = counts.data?.updates_unread ?? 0
  const list = (
    <div data-pane="list" style={openId && !narrow ? LIST_OPEN_STYLE : LIST_ALONE_STYLE}>
      <PageHeader
        eyebrow="Account"
        title="Inbox"
        subtitle="Work waiting on you, and everything else that happened. Kept for 90 days."
      />
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:px-4 tw:pb-2">
        <FilterTabs
          label="Inbox sections"
          value={tab}
          onChange={setTab}
          tabs={[
            {
              value: 'needs_you',
              label: 'Needs you',
              count: counts.data?.needs_you ?? (needsYou.data ? needsRows.length : undefined),
            },
            { value: 'updates', label: 'Updates', count: updatesUnread || undefined },
          ]}
        />
        {tabRows.length > 0 && (
          <FacetFilter
            label="Filter the Inbox"
            facets={[TYPE_FACET]}
            rows={tabRows}
            selection={selection}
            onChange={setSelection}
            menu={menu}
            counts
          />
        )}
        {tab === 'updates' && !updates.isError && (
          <div className="tw:ml-auto">
            <MarkUpdatesRead busy={markUpdates.isPending} onClick={() => markUpdates.mutate()} />
          </div>
        )}
      </div>
      {types.length > 0 && (
        <div className="tw:px-4 tw:pb-2">
          <FacetChips
            facets={[TYPE_FACET]}
            selection={selection}
            onChange={setSelection}
            onEdit={(key) => menu.openAt(key)}
          />
        </div>
      )}
      {listBody}
    </div>
  )

  const pane = openId ? (
    <InboxPane
      item={selected}
      content={selected ? paneContent(selected, routes) : { kind: 'summary' }}
      fullScreen={narrow}
      now={now}
      onClose={close}
      onOpenPage={(item, href) => openPage.mutate({ item, href })}
      onLeave={onLeave}
    />
  ) : null

  if (narrow) return pane ?? list
  return (
    <div style={SPLIT_STYLE}>
      {list}
      {pane && (
        <div className="tw:border-l tw:border-border" style={PANE_STYLE}>
          {pane}
        </div>
      )}
    </div>
  )
}
