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
  ConfirmAction,
  FacetChips,
  FacetFilter,
  StateView,
  useFacetMenu,
  type Facet,
  type FacetSelection,
} from '../../patterns'
import { Button } from '@keboola/design'
import { Inbox as InboxIcon } from '@keboola/design/icons'
import { failureText } from '../user-memory/format'
import { notificationsApi, type NotificationItem, type NotificationPage } from './api'
import { isHandled, type CellState } from './state'
import { InboxList } from './InboxList'
import { RowMenu, RowSheet } from './RowMenu'
import { itemLink, UNDO_MS, type RowActions, type RowMenuTarget } from './rowActions'
import { InboxToolbar } from './InboxToolbar'
import { groupRows, useInboxDisplay } from './display'
import { activityAt, cappedCount } from './format'
import { InboxPane } from './InboxPane'
import { paneContent, type PaneRoute } from './paneContent'
import { typesOf, withTypes, type InboxSearch, type InboxTab } from './inboxSearch'
import { isBacklog, kindLabel } from './kinds'
import { ListSkeleton } from './skeletons'
import { LoadMore } from './LoadMore'
import { syncRailBadge } from './railBadge'
import { useInboxKeys } from './useInboxKeys'
import { useFoldedGroups } from './useFoldedGroups'
import { PHONE_QUERY, useNarrow } from '../../patterns/useNarrow'

const SPLIT_QUERY = '(max-width: 1023px)'

const NEEDS_YOU = ['notifications', 'needs_you'] as const
const UPDATES = ['notifications', 'updates'] as const
const COUNTS = ['notifications', 'counts'] as const
const INBOX_MUTATION = ['inbox'] as const
const REFRESH_MS = 60_000
export const inboxTiming = { staleMs: 3_000 }
const REFRESH_DEBOUNCE_MS = 400
const TYPE_FACET: Facet<NotificationItem> = {
  key: 'type',
  label: 'Type',
  values: (item) => (isBacklog(item) ? [] : [kindLabel(item)]),
}

const UNAVAILABLE =
  'The Inbox is not available on this instance: it needs the Postgres app-state backend.'

const MIN_SPLIT_HEIGHT = 384
const LIST_STYLE: CSSProperties = {
  flex: '0 0 400px',
  minWidth: 0,
  height: '100%',
  display: 'flex',
  flexDirection: 'column',
  borderRight: '1px solid var(--ds-border)',
}
const LIST_ALONE_STYLE: CSSProperties = {
  flex: '1 1 auto',
  minWidth: 0,
  height: '100%',
  display: 'flex',
  flexDirection: 'column',
}
const LIST_SCROLL_STYLE: CSSProperties = { flex: 1, minHeight: 0, overflowY: 'auto' }
const PANE_STYLE: CSSProperties = { flex: '1 1 auto', minWidth: 0, height: '100%' }
const PHONE_SCROLL_PADDING = 'calc(env(safe-area-inset-bottom) + 64px)'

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

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`
}

const KBD: CSSProperties = {
  display: 'inline-flex',
  alignItems: 'center',
  justifyContent: 'center',
  height: 20,
  padding: '0 6px',
  borderRadius: 4,
  border: '1px solid var(--ds-border)',
  fontSize: 11,
  fontFamily: 'inherit',
  color: 'var(--ds-text-muted)',
  boxSizing: 'border-box',
}

function Hint() {
  return (
    <p
      className="tw:m-0"
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 6,
        fontSize: 12,
        color: 'var(--ds-text-muted)',
      }}
    >
      <kbd style={KBD}>↑</kbd>
      <kbd style={KBD}>↓</kbd>
      <span>move</span>
      <span aria-hidden>·</span>
      <kbd style={KBD}>↵</kbd>
      <span>open</span>
      <span aria-hidden>·</span>
      <kbd style={KBD}>Esc</kbd>
      <span>close</span>
    </p>
  )
}

function ListEmpty({ tab }: { tab: InboxTab }) {
  return (
    <div
      data-list-empty
      style={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        gap: 8,
        padding: '56px 24px',
        textAlign: 'center',
      }}
    >
      <InboxIcon
        aria-hidden
        size={32}
        strokeWidth={1.25}
        style={{ color: 'var(--ds-text-disabled)' }}
      />
      <p
        className="tw:m-0"
        style={{ fontSize: 14, fontWeight: 500, color: 'var(--ds-text-secondary)' }}
      >
        {tab === 'updates' ? 'No updates yet' : 'Nothing needs you right now'}
      </p>
      {tab === 'updates' && (
        <p className="tw:m-0" style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>
          When someone mentions you, shares something with you or your work changes, it appears
          here.
        </p>
      )}
    </div>
  )
}

function EmptyPane({
  text,
  link,
}: {
  text: string
  link?: { label: string; onClick: () => void }
}) {
  return (
    <div
      className="tw:flex tw:h-full tw:flex-col tw:items-center tw:justify-center"
      style={{ gap: 12 }}
    >
      <InboxIcon
        aria-hidden
        size={40}
        strokeWidth={1.25}
        style={{ color: 'var(--ds-text-disabled)' }}
      />
      <p
        className="tw:m-0"
        style={{ fontSize: 14, fontWeight: 500, color: 'var(--ds-text-secondary)' }}
      >
        {text}
      </p>
      {link && (
        <Button
          type="button"
          variant="invisible"
          size="small"
          style={{ fontSize: 13 }}
          onClick={link.onClick}
        >
          {link.label}
        </Button>
      )}
      <Hint />
    </div>
  )
}

export function emptyPaneText({
  tab,
  isAdmin,
  needsYou,
  updatesUnread,
  forYou,
}: {
  tab: InboxTab
  isAdmin: boolean
  needsYou: number
  updatesUnread: number
  forYou: number
}): string {
  if (tab === 'updates')
    return updatesUnread > 0 ? `${cappedCount(updatesUnread)} unread` : 'Nothing new in Updates'
  if (needsYou <= 0) return 'Nothing needs you right now'
  const lead = `${cappedCount(needsYou)} ${needsYou === 1 ? 'needs' : 'need'} you`
  if (!isAdmin) return lead
  const mine = Math.min(forYou, needsYou)
  return `${lead} · ${mine} for you, ${needsYou - mine} in admin queues`
}

export interface InboxPageProps {
  api: ApiClient
  routes: PaneRoute[]
  search: InboxSearch
  onSearch: (next: InboxSearch, replace?: boolean) => void
  onLeave: (href: string) => void
  isAdmin?: boolean
}

export function InboxPage({
  api,
  routes,
  search,
  onSearch,
  onLeave,
  isAdmin = false,
}: InboxPageProps) {
  const client = useMemo(() => notificationsApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()
  const narrow = useNarrow(SPLIT_QUERY)
  const phone = useNarrow(PHONE_QUERY)
  const refocus = useRef<string | null>(null)
  const rows = useRef<Map<string, HTMLAnchorElement>>(new Map())
  const split = useRef<HTMLDivElement>(null)
  const splitHeight = useViewportRest(split, true)
  const tab: InboxTab = search.tab ?? 'needs_you'
  const openId = search.item

  const needsYou = useInfiniteQuery({
    queryKey: NEEDS_YOU,
    queryFn: ({ pageParam }) => client.list('needs_you', pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchInterval: REFRESH_MS,
    staleTime: inboxTiming.staleMs,
  })
  const updates = useInfiniteQuery({
    queryKey: UPDATES,
    queryFn: ({ pageParam }) => client.list('updates', pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchInterval: REFRESH_MS,
    staleTime: inboxTiming.staleMs,
  })
  const counts = useQuery({
    queryKey: COUNTS,
    queryFn: async () => {
      const latest = await client.unreadCount()
      syncRailBadge(latest)
      return latest
    },
    refetchInterval: REFRESH_MS,
    staleTime: inboxTiming.staleMs,
  })
  const refetchCounts = counts.refetch
  const refreshedAt = Math.max(needsYou.dataUpdatedAt, updates.dataUpdatedAt)
  const listStamps = useRef({ needs: 0, updates: 0 })
  useEffect(() => {
    const before = listStamps.current
    const changedAfterLoad =
      (before.needs > 0 && needsYou.dataUpdatedAt !== before.needs) ||
      (before.updates > 0 && updates.dataUpdatedAt !== before.updates)
    listStamps.current = { needs: needsYou.dataUpdatedAt, updates: updates.dataUpdatedAt }
    if (changedAfterLoad) void refetchCounts()
  }, [needsYou.dataUpdatedAt, updates.dataUpdatedAt, refetchCounts])
  const now = useMemo(() => (refreshedAt ? new Date(refreshedAt) : new Date()), [refreshedAt])

  const fail = (e: Error) => toast(failureText(e), 'error')

  const needsItems = useMemo(
    () => needsYou.data?.pages.flatMap((page) => page.items),
    [needsYou.data],
  )
  const newCount = counts.data?.needs_you_new ?? 0
  const seenSent = useRef(false)
  useEffect(() => {
    if (tab !== 'needs_you') return
    if (newCount === 0) {
      seenSent.current = false
      return
    }
    if (seenSent.current) return
    seenSent.current = true
    void (async () => {
      await client.seen()
      const first = await refetchCounts()
      if ((first.data?.needs_you_new ?? 0) === 0) return
      await client.seen()
      await refetchCounts()
    })()
  }, [tab, newCount, client, refetchCounts])

  useEffect(() => {
    const resync = () => {
      if (document.visibilityState === 'hidden') return
      void queryClient.refetchQueries(
        { queryKey: ['notifications'], stale: true },
        { cancelRefetch: false },
      )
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
  const keepUnread = useRef<Set<string>>(new Set())
  const patchRead = useCallback(
    (id: string, readAt: string | null) => {
      const patch = (data: InfiniteData<NotificationPage> | undefined) =>
        data && {
          ...data,
          pages: data.pages.map((page) => ({
            ...page,
            items: page.items.map((row) => (row.id === id ? { ...row, read_at: readAt } : row)),
          })),
        }
      queryClient.setQueryData(NEEDS_YOU, patch)
      queryClient.setQueryData(UPDATES, patch)
    },
    [queryClient],
  )
  const dropFromCache = useCallback(
    (id: string) => {
      const drop = (data: InfiniteData<NotificationPage> | undefined) =>
        data && {
          ...data,
          pages: data.pages.map((page) => ({
            ...page,
            items: page.items.filter((row) => row.id !== id),
          })),
        }
      queryClient.setQueryData(NEEDS_YOU, drop)
      queryClient.setQueryData(UPDATES, drop)
    },
    [queryClient],
  )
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
      if (item.read_at || marked.current.has(item.id) || keepUnread.current.has(item.id)) return
      marked.current.add(item.id)
      markReadOnce(item)
    },
    [markReadOnce],
  )

  const refreshTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const refreshNotifications = useCallback(() => {
    clearTimeout(refreshTimer.current)
    refreshTimer.current = setTimeout(
      () => void queryClient.invalidateQueries({ queryKey: ['notifications'] }),
      REFRESH_DEBOUNCE_MS,
    )
  }, [queryClient])
  useEffect(() => () => clearTimeout(refreshTimer.current), [])
  useEffect(() => {
    return queryClient.getMutationCache().subscribe((event) => {
      if (event.type !== 'updated' || event.mutation.state.status !== 'success') return
      if (event.mutation.options.mutationKey?.[0] === INBOX_MUTATION[0]) return
      refreshNotifications()
    })
  }, [queryClient, refreshNotifications])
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
  const [hidden, setHidden] = useState<ReadonlySet<string>>(new Set())
  const visibleUpdates = useMemo(
    () => updateRows.filter((item) => !hidden.has(item.id)),
    [updateRows, hidden],
  )
  const [pinned, setPinned] = useState<{
    item: NotificationItem
    index: number
    at: string
  } | null>(null)
  const prevNeeds = useRef<NotificationItem[]>([])
  const awaiting = useRef<{ id: string; index: number; at: string } | null>(null)
  useEffect(() => {
    setPinned(null)
    awaiting.current = null
  }, [openId, tab])
  useEffect(() => {
    const before = prevNeeds.current
    prevNeeds.current = needsRows
    if (tab !== 'needs_you' || !openId || pinned) return
    if (!awaiting.current) {
      const index = before.findIndex((row) => row.id === openId)
      if (index < 0 || needsRows.some((row) => row.id === openId)) return
      awaiting.current = { id: openId, index, at: activityAt(before[index]!) }
    }
    const waiting = awaiting.current
    const handled = updateRows.find((row) => row.id === waiting.id && row.resolved_at)
    if (!handled) return
    awaiting.current = null
    setPinned({ item: handled, index: waiting.index, at: waiting.at })
    toast('Handled · moved to Updates', 'success')
  }, [needsRows, updateRows, openId, tab, pinned, toast])
  const needsWithPinned = useMemo(() => {
    if (!pinned || needsRows.some((row) => row.id === pinned.item.id)) return needsRows
    const next = [...needsRows]
    next.splice(Math.min(pinned.index, next.length), 0, pinned.item)
    return next
  }, [needsRows, pinned])
  const visibleNeeds = useMemo(
    () => needsWithPinned.filter((item) => !hidden.has(item.id)),
    [needsWithPinned, hidden],
  )
  const tabRows = tab === 'updates' ? visibleUpdates : visibleNeeds
  const readUpdateCount = visibleUpdates.filter((item) => item.read_at).length
  const shown = useMemo(() => {
    const wanted = typeKey ? typeKey.split(',') : []
    return wanted.length ? tabRows.filter((item) => wanted.includes(kindLabel(item))) : tabRows
  }, [tabRows, typeKey])

  const [display, setDisplay] = useInboxDisplay(tab)
  const isNew = useCallback((item: NotificationItem) => !item.read_at, [])
  const sections = isAdmin && tab === 'needs_you'
  const groups = useMemo(
    () =>
      groupRows(shown, display, isNew, now, {
        sections,
        held: pinned ? { id: pinned.item.id, at: pinned.at } : undefined,
      }),
    [shown, display, isNew, now, sections, pinned],
  )

  const [folded, toggleGroup] = useFoldedGroups()
  const order = useMemo(
    () =>
      groups.flatMap((group) =>
        group.label !== null && folded.has(group.key)
          ? []
          : group.backlog
            ? [...group.rows, group.backlog]
            : group.rows,
      ),
    [groups, folded],
  )
  const selected = openId
    ? (needsRows.find((item) => item.id === openId) ??
      updateRows.find((item) => item.id === openId))
    : undefined

  useEffect(() => {
    if (selected) markReadNow(selected)
  }, [selected, markReadNow])

  const open = useCallback(
    (item: NotificationItem, replace = false) => {
      keepUnread.current.delete(item.id)
      onSearch({ ...search, item: item.id }, replace)
      markReadNow(item)
    },
    [onSearch, search, markReadNow],
  )
  const close = useCallback(() => {
    refocus.current = openId ?? null
    const rest = { ...search }
    delete rest.item
    onSearch(rest, true)
  }, [onSearch, search, openId])

  useEffect(() => {
    if (openId || !refocus.current) return
    const row = rows.current.get(refocus.current)
    if (!row) return
    refocus.current = null
    row.focus()
    row.scrollIntoView?.({ block: 'nearest' })
  })

  const menu = useFacetMenu()

  const pendingRemovals = useRef(
    new Map<
      string,
      { timer: ReturnType<typeof setTimeout>; item: NotificationItem; dismiss: () => void }
    >(),
  )
  const unhide = useCallback((id: string) => {
    setHidden((current) => {
      const next = new Set(current)
      next.delete(id)
      return next
    })
  }, [])
  const commitRemoval = useCallback(
    (item: NotificationItem, init: { keepalive?: boolean } = {}) => {
      const settle = () => {
        dropFromCache(item.id)
        unhide(item.id)
        void queryClient.invalidateQueries({ queryKey: ['notifications'] })
      }
      return client
        .remove(item.id, init)
        .then(settle)
        .catch((error: Error) => {
          if (error instanceof ApiError && error.status === 404) {
            settle()
            return
          }
          unhide(item.id)
          toast(failureText(error), 'error')
        })
    },
    [client, dropFromCache, unhide, queryClient, toast],
  )
  const flushRemovals = useCallback(
    (init: { keepalive?: boolean } = {}) => {
      pendingRemovals.current.forEach(({ timer, item, dismiss }) => {
        clearTimeout(timer)
        dismiss()
        void commitRemoval(item, init)
      })
      pendingRemovals.current.clear()
    },
    [commitRemoval],
  )
  useEffect(() => {
    const onPageHide = () => flushRemovals({ keepalive: true })
    window.addEventListener('pagehide', onPageHide)
    return () => {
      window.removeEventListener('pagehide', onPageHide)
      flushRemovals()
    }
  }, [flushRemovals])

  const setRead = useCallback(
    (item: NotificationItem, read: boolean) => {
      patchRead(item.id, read ? new Date().toISOString() : null)
      if (read) {
        marked.current.add(item.id)
        keepUnread.current.delete(item.id)
      } else {
        marked.current.delete(item.id)
        keepUnread.current.add(item.id)
      }
      const call = read ? client.markRead(item.id) : client.markUnread(item.id)
      call
        .then(() => refetchCounts())
        .catch((error: Error) => {
          void queryClient.invalidateQueries({ queryKey: ['notifications'] })
          toast(failureText(error), 'error')
        })
    },
    [client, patchRead, refetchCounts, queryClient, toast],
  )
  const toggleRead = useCallback(
    (item: NotificationItem) => setRead(item, !item.read_at),
    [setRead],
  )
  const remove = useCallback(
    (item: NotificationItem) => {
      if (pendingRemovals.current.has(item.id)) return
      setHidden((current) => new Set(current).add(item.id))
      if (openId === item.id) close()
      const timer = setTimeout(() => {
        pendingRemovals.current.delete(item.id)
        void commitRemoval(item)
      }, UNDO_MS)
      const dismiss = toast('Deleted', 'success', {
        timeout: UNDO_MS,
        action: {
          label: 'Undo',
          onClick: () => {
            const pending = pendingRemovals.current.get(item.id)
            if (!pending) return
            clearTimeout(pending.timer)
            pendingRemovals.current.delete(item.id)
            unhide(item.id)
          },
        },
      })
      pendingRemovals.current.set(item.id, { timer, item, dismiss })
    },
    [openId, close, commitRemoval, toast, unhide],
  )
  const swipe = useCallback(
    (item: NotificationItem) => {
      if (tab === 'updates') {
        remove(item)
        return
      }
      const read = !item.read_at
      setRead(item, read)
      toast(read ? 'Marked as read' : 'Marked as unread', 'success', {
        timeout: UNDO_MS,
        action: { label: 'Undo', onClick: () => setRead(item, !read) },
      })
    },
    [tab, remove, setRead, toast],
  )
  const copyLink = useCallback(
    (item: NotificationItem) => {
      const write = navigator.clipboard?.writeText(itemLink(item))
      if (!write) {
        toast('Could not copy the link', 'error')
        return
      }
      write
        .then(() => toast('Link copied', 'success'))
        .catch(() => toast('Could not copy the link', 'error'))
    },
    [toast],
  )
  const openMutate = openPage.mutate
  const openFull = useCallback(
    (item: NotificationItem) => {
      if (item.url) openMutate({ item, href: item.url })
    },
    [openMutate],
  )
  const actions: RowActions = useMemo(
    () => ({ toggleRead, openFull, copyLink, remove, swipe, canRemove: tab === 'updates' }),
    [toggleRead, openFull, copyLink, remove, swipe, tab],
  )
  const [rowMenu, setRowMenu] = useState<RowMenuTarget | null>(null)
  const [sheetItem, setSheetItem] = useState<NotificationItem | null>(null)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const deleteRead = useMutation({
    mutationKey: INBOX_MUTATION,
    mutationFn: () => client.removeReadUpdates(),
    onSuccess: async ({ deleted }) => {
      setConfirmDelete(false)
      await queryClient.invalidateQueries({ queryKey: ['notifications'] })
      toast(`Deleted ${plural(deleted, 'read update', 'read updates')}`, 'success')
    },
    onError: (error: Error) => {
      setConfirmDelete(false)
      fail(error)
    },
  })

  useInboxKeys({ order, openId, rows: rows.current, open, close, paused: menu.open, actions })

  const setTab = (value: string) => onSearch(value === 'updates' ? { tab: 'updates' } : {}, false)
  const selection: FacetSelection = { type: types }
  const setSelection = (next: FacetSelection) => onSearch(withTypes(search, next.type ?? []), true)

  const query = tab === 'updates' ? updates : needsYou
  const listError = query.error
  const cellState: CellState = { isNew, needsYouTab: tab === 'needs_you', phone }

  const listBody = query.isPending ? (
    <ListSkeleton phone={phone} />
  ) : listError ? (
    <StateView
      state="failed"
      message={failedText(listError)}
      action={
        <Button variant="secondary" size="small" onClick={() => void query.refetch()}>
          Try again
        </Button>
      }
    />
  ) : groups.length === 0 && types.length > 0 ? (
    <>
      <StateView
        state="nothing_found"
        message={`Nothing of type ${types.join(' or ')} in ${query.hasNextPage ? 'what is loaded of ' : ''}${tab === 'updates' ? 'Updates' : 'Needs you'}.`}
      />
      {query.hasNextPage && (
        <LoadMore busy={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()} />
      )}
    </>
  ) : groups.length === 0 ? (
    query.hasNextPage ? (
      <LoadMore busy={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()} />
    ) : (
      <ListEmpty tab={tab} />
    )
  ) : (
    <InboxList
      search={search}
      groups={groups}
      openId={openId}
      state={cellState}
      now={now}
      actions={actions}
      folded={folded}
      onToggleGroup={toggleGroup}
      menuId={rowMenu?.item.id}
      onMenu={(item, x, y) => setRowMenu({ item, x, y })}
      onLongPress={setSheetItem}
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

  const hiddenUnread = updateRows.filter(
    (item) => hidden.has(item.id) && !item.read_at && !item.resolved_at,
  ).length
  const updatesUnread = Math.max(0, (counts.data?.updates_unread ?? 0) - hiddenUnread)
  const needsYouCount = counts.data?.needs_you ?? 0
  const list = (
    <div data-pane="list" style={narrow ? LIST_ALONE_STYLE : LIST_STYLE}>
      <InboxToolbar
        tab={tab}
        needsYouCount={needsYouCount}
        updatesCount={updatesUnread}
        onTab={(next) => setTab(next)}
        filter={
          <FacetFilter
            label="Filter the Inbox"
            facets={[TYPE_FACET]}
            rows={tabRows}
            selection={selection}
            onChange={setSelection}
            menu={menu}
            counts
            trigger="icon"
          />
        }
        display={display}
        onDisplay={setDisplay}
        markUpdatesBusy={markUpdates.isPending}
        onMarkUpdates={() => markUpdates.mutate()}
        showDeleteRead={readUpdateCount > 0}
        onDeleteRead={() => setConfirmDelete(true)}
        phone={phone}
      />
      {types.length > 0 && (
        <div style={{ padding: '8px 16px' }}>
          <FacetChips
            facets={[TYPE_FACET]}
            selection={selection}
            onChange={setSelection}
            onEdit={(key) => menu.openAt(key)}
          />
        </div>
      )}
      <div
        style={
          phone ? { ...LIST_SCROLL_STYLE, paddingBottom: PHONE_SCROLL_PADDING } : LIST_SCROLL_STYLE
        }
      >
        {listBody}
      </div>
      <p className="tw:sr-only" aria-live="polite">
        {selected ? `Opened: ${selected.title}` : ''}
      </p>
    </div>
  )

  const pane = openId ? (
    <InboxPane
      api={api}
      item={selected}
      loading={needsYou.isPending || updates.isPending}
      content={selected ? paneContent(selected, routes) : { kind: 'summary' }}
      fullScreen={narrow}
      now={now}
      onClose={close}
      onOpenPage={(item, href) => openPage.mutate({ item, href })}
      onMarkRead={markReadNow}
      onLeave={onLeave}
      onChanged={refreshNotifications}
    />
  ) : null

  const forYou = needsRows.filter((item) => !isHandled(item) && item.kind !== 'admin_queue').length
  const body = narrow ? (
    <div style={{ flex: '1 1 auto', minWidth: 0, height: '100%' }}>{pane ?? list}</div>
  ) : (
    <>
      {list}
      <div style={PANE_STYLE}>
        {pane ??
          (counts.data && tabRows.length > 0 ? (
            <EmptyPane
              link={
                tab === 'updates' && updatesUnread === 0 && needsYouCount > 0
                  ? {
                      label: `${cappedCount(needsYouCount)} ${needsYouCount === 1 ? 'needs' : 'need'} you`,
                      onClick: () => setTab('needs_you'),
                    }
                  : undefined
              }
              text={emptyPaneText({
                tab,
                isAdmin,
                needsYou: needsYouCount,
                updatesUnread,
                forYou,
              })}
            />
          ) : null)}
      </div>
    </>
  )
  return (
    <div ref={split} style={{ display: 'flex', height: splitHeight || '100dvh' }}>
      {body}
      <RowMenu target={rowMenu} actions={actions} onClose={() => setRowMenu(null)} />
      <RowSheet item={sheetItem} actions={actions} onClose={() => setSheetItem(null)} />
      {confirmDelete && (
        <ConfirmAction
          open={confirmDelete}
          title="Delete all read updates?"
          body={`This deletes ${updates.hasNextPage ? 'every read update, including ones not loaded yet' : plural(readUpdateCount, 'read update', 'read updates')}. Unread updates and work that needs you are kept.`}
          confirmLabel="Delete"
          busyLabel="Deleting…"
          busy={deleteRead.isPending}
          onCancel={() => setConfirmDelete(false)}
          onConfirm={() => deleteRead.mutate()}
        />
      )}
    </div>
  )
}
