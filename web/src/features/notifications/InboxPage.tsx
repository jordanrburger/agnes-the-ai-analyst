import { useRouter } from '@tanstack/react-router'
import {
  type InfiniteData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type RefObject,
} from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { useAppToast } from '../../components/Toaster'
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
import { Button } from '@keboola/design'
import { failureText } from '../user-memory/format'
import { notificationsApi, type NotificationItem, type NotificationPage } from './api'
import { isUnread, type CellState } from './state'
import { activityAt, DAY_GROUPS, dayGroup } from './format'
import { InboxList, type InboxGroup } from './InboxList'
import { InboxPane } from './InboxPane'
import { paneContent, type PaneRoute } from './paneContent'
import { typesOf, withTypes, type InboxSearch, type InboxTab } from './inboxSearch'
import { kindStyle } from './kinds'
import { LoadMore } from './LoadMore'
import { MarkUpdatesRead } from './MarkUpdatesRead'
import { syncRailBadge } from './railBadge'
import { useInboxKeys } from './useInboxKeys'
import { useNarrow } from './useNarrow'

const SPLIT_QUERY = '(max-width: 1023px)'

const NEEDS_YOU = ['notifications', 'needs_you'] as const
const UPDATES = ['notifications', 'updates'] as const
const COUNTS = ['notifications', 'counts'] as const
const INBOX_MUTATION = ['inbox'] as const
const REFRESH_MS = 60_000
const TYPE_FACET: Facet<NotificationItem> = {
  key: 'type',
  label: 'Type',
  values: (item) => [kindStyle(item.kind).label],
}

const UNAVAILABLE =
  'The Inbox is not available on this instance: it needs the Postgres app-state backend.'

const MIN_SPLIT_HEIGHT = 384
const LIST_OPEN_STYLE: CSSProperties = {
  flex: '0 0 26rem',
  maxWidth: '26rem',
  minWidth: 0,
  height: '100%',
  overflowY: 'auto',
}
const LIST_ALONE_STYLE: CSSProperties = {
  flex: '1 1 auto',
  maxWidth: '60rem',
  minWidth: 0,
  height: '100%',
  overflowY: 'auto',
}
const PANE_STYLE: CSSProperties = { flex: '1 1 auto', minWidth: 0, height: '100%' }

function useViewportRest(ref: RefObject<HTMLElement | null>, active: boolean): number {
  const [height, setHeight] = useState(0)
  useLayoutEffect(() => {
    if (!active) return
    const measure = () => {
      const el = ref.current
      if (!el) return
      const top = el.getBoundingClientRect().top + window.scrollY
      setHeight(Math.max(MIN_SPLIT_HEIGHT, window.innerHeight - top))
    }
    measure()
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  }, [ref, active])
  return height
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
  routes: PaneRoute[]
  search: InboxSearch
  onSearch: (next: InboxSearch, replace?: boolean) => void
  onLeave: (href: string) => void
}

export function InboxPage({ api, routes, search, onSearch, onLeave }: InboxPageProps) {
  const client = useMemo(() => notificationsApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()
  const router = useRouter()
  const narrow = useNarrow(SPLIT_QUERY)
  const openedHere = useRef(false)
  const refocus = useRef<string | null>(null)
  const seen = useRef<Set<string>>(new Set())
  const rows = useRef<Map<string, HTMLAnchorElement>>(new Map())
  const split = useRef<HTMLDivElement>(null)
  const splitHeight = useViewportRest(split, !narrow)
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
  const refreshedAt = Math.max(needsYou.dataUpdatedAt, updates.dataUpdatedAt)
  const now = useMemo(() => (refreshedAt ? new Date(refreshedAt) : new Date()), [refreshedAt])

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

  const marked = useRef<Set<string>>(new Set())
  const markRead = useMutation({
    mutationKey: INBOX_MUTATION,
    mutationFn: (item: NotificationItem) => client.markRead(item.id),
    onMutate: (item) => {
      const stamp = new Date().toISOString()
      const patch = (data: InfiniteData<NotificationPage> | undefined) =>
        data && {
          ...data,
          pages: data.pages.map((page) => ({
            ...page,
            items: page.items.map((row) =>
              row.id === item.id && !row.read_at ? { ...row, read_at: stamp } : row,
            ),
          })),
        }
      queryClient.setQueryData(NEEDS_YOU, patch)
      queryClient.setQueryData(UPDATES, patch)
    },
    onSuccess: () => void refetchCounts(),
    onError: (error, item) => {
      marked.current.delete(item.id)
      fail(error)
    },
  })
  const markReadOnce = markRead.mutate
  const markReadNow = useCallback(
    (item: NotificationItem) => {
      if (item.read_at || marked.current.has(item.id)) return
      marked.current.add(item.id)
      markReadOnce(item)
    },
    [markReadOnce],
  )

  useEffect(() => {
    if (!openId) return
    let pending: ReturnType<typeof setTimeout> | undefined
    const unsubscribe = queryClient.getMutationCache().subscribe((event) => {
      if (event.type !== 'updated' || event.mutation.state.status !== 'success') return
      if (event.mutation.options.mutationKey?.[0] === INBOX_MUTATION[0]) return
      clearTimeout(pending)
      pending = setTimeout(
        () => void queryClient.invalidateQueries({ queryKey: ['notifications'] }),
        300,
      )
    })
    return () => {
      clearTimeout(pending)
      unsubscribe()
    }
  }, [openId, queryClient])
  const openPage = useMutation({
    mutationFn: async ({ item, href }: { item: NotificationItem; href: string }) => {
      if (!item.read_at) await client.markRead(item.id)
      return href
    },
    onSuccess: (href) => window.location.assign(href),
    onError: fail,
  })
  const markUpdates = useMutation({
    mutationKey: INBOX_MUTATION,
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

  useEffect(() => {
    if (selected) markReadNow(selected)
  }, [selected, markReadNow])

  const open = useCallback(
    (item: NotificationItem, replace = false) => {
      if (!replace && !search.item) openedHere.current = true
      onSearch({ ...search, item: item.id }, replace)
      markReadNow(item)
    },
    [onSearch, search, markReadNow],
  )
  const close = useCallback(() => {
    refocus.current = openId ?? null
    if (openedHere.current) {
      openedHere.current = false
      router.history.back()
      return
    }
    const rest = { ...search }
    delete rest.item
    onSearch(rest, true)
  }, [onSearch, search, openId, router])

  useEffect(() => {
    if (!openId) openedHere.current = false
  }, [openId])

  useEffect(() => {
    if (openId || !refocus.current) return
    const row = rows.current.get(refocus.current)
    if (!row) return
    refocus.current = null
    row.focus()
    row.scrollIntoView?.({ block: 'nearest' })
  })

  const menu = useFacetMenu()
  useInboxKeys({ order, openId, rows: rows.current, open, close, paused: menu.open })

  const setTab = (value: string) => onSearch(value === 'updates' ? { tab: 'updates' } : {}, false)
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
    <StateView
      state="failed"
      message={failedText(listError)}
      action={
        <Button variant="outline" size="small" onClick={() => void query.refetch()}>
          Try again
        </Button>
      }
    />
  ) : order.length === 0 && types.length > 0 ? (
    <>
      <StateView
        state="nothing_found"
        message={`Nothing of type ${types.join(' or ')} in ${query.hasNextPage ? 'what is loaded of ' : ''}${tab === 'updates' ? 'Updates' : 'Needs you'}.`}
      />
      {query.hasNextPage && (
        <LoadMore busy={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()} />
      )}
    </>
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
              count: counts.data?.needs_you || undefined,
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
      <p className="tw:sr-only" aria-live="polite">
        {selected ? `Opened: ${selected.title}` : ''}
      </p>
    </div>
  )

  const pane = openId ? (
    <InboxPane
      item={selected}
      loading={needsYou.isPending || updates.isPending}
      content={selected ? paneContent(selected, routes) : { kind: 'summary' }}
      fullScreen={narrow}
      now={now}
      onClose={close}
      onOpenPage={(item, href) => openPage.mutate({ item, href })}
      onMarkRead={markReadNow}
      onLeave={onLeave}
    />
  ) : null

  if (narrow) return pane ?? list
  return (
    <div ref={split} style={{ display: 'flex', height: splitHeight || undefined }}>
      {list}
      {pane && (
        <div className="tw:border-l tw:border-border" style={PANE_STYLE}>
          {pane}
        </div>
      )}
    </div>
  )
}
