import {
  type InfiniteData,
  useInfiniteQuery,
  useMutation,
  useQueryClient,
} from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { useRouter } from '@tanstack/react-router'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { toast } from '../../patterns/toast'
import { copyText } from '../../patterns/useCopy'
import {
  ConfirmAction,
  FacetChips,
  FacetFilter,
  KeyHints,
  listKeyHints,
  LoadMore,
  StateView,
  useFacetMenu,
  type Facet,
  type FacetSelection,
} from '../../patterns'
import { Button } from '@keboola/design'
import { Inbox as InboxIcon } from '@keboola/design/icons'
import { failureText } from '../user-memory/format'
import { notificationsApi, type NotificationItem, type NotificationPage } from './api'
import { type CellState } from './state'
import { InboxLeadRow, InboxList, type InboxLeadGroup } from './InboxList'
import { flagSeverity } from './panels/agentFlagModel'
import { useOpenAgentFlags } from './panels/useAgentFlag'
import { RowMenu, RowSheet } from './RowMenu'
import { itemLink, UNDO_MS, type RowActions, type RowMenuTarget } from './rowActions'
import { InboxToolbar } from './InboxToolbar'
import { groupRows, useInboxDisplay } from './display'
import { activityAt, cappedCount } from './format'
import { InboxPane } from './InboxPane'
import { takeHandledNote } from '../../handledNote'
import { paneContent, type PaneRoute } from './paneContent'
import { typesOf, withTypes, type InboxSearch, type InboxTab } from './inboxSearch'
import { isBacklog, kindLabel } from './kinds'
import { ListSkeleton } from './skeletons'
import { LoadMore as ClassicLoadMore } from './LoadMore'
import { useLookNext } from '../../patterns/look'
import { NEEDS_YOU_KEY, SIGNALS_KEY, useNeedsYou } from '../dashboard/needsYouSource'
import { useInboxKeys } from './useInboxKeys'
import { useFoldedGroups } from './useFoldedGroups'
import { SplitView } from '../../patterns/SplitView'
import { InlineAnswer } from '../../patterns'
import { agentFix } from '../agent-fixes/model'
import { syncRailBadge } from './railBadge'
import { LeadResolve, NotificationResolve, RequestNotice } from './ResolveActions'
import { inlineKind, useInboxResolve } from './useInboxResolve'
import { SignalPane, isSignalRowId, type SignalDay } from './SignalPane'
import { PHONE_QUERY, SPLIT_QUERY, useNarrow } from '../../patterns/useNarrow'
import { pluralWord, pluralize } from '../../patterns/pluralize'

const NEEDS_YOU = NEEDS_YOU_KEY
const UPDATES = ['notifications', 'updates'] as const
const INBOX_MUTATION = ['inbox'] as const
const REFRESH_MS = 60_000
export const inboxTiming = { staleMs: 3_000 }
const REFRESH_DEBOUNCE_MS = 400
const TYPE_FACET: Facet<NotificationItem> = {
  key: 'type',
  label: 'Type',
  values: (item) => (isBacklog(item) ? [] : [kindLabel(item)]),
}

const LEAD_GROUPS = [
  { key: 'lead-agents', label: 'Agents', kind: 'agent' },
  { key: 'lead-admin', label: 'Admin checks', kind: 'signal' },
] as const

const UNAVAILABLE =
  'The Inbox is not available on this instance: it needs the Postgres app-state backend.'

const LIST_STYLE: CSSProperties = {
  flex: '1 1 auto',
  minHeight: 0,
  display: 'flex',
  flexDirection: 'column',
}
const LIST_SCROLL_STYLE: CSSProperties = { flex: 1, minHeight: 0, overflowY: 'auto' }
const PHONE_SCROLL_PADDING = 'calc(env(safe-area-inset-bottom) + 64px)'

function failedText(error: Error): string {
  return error instanceof ApiError && error.status === 501
    ? UNAVAILABLE
    : 'Failed to load the Inbox: ' + failureText(error)
}

function MoreRows({ busy, onLoad }: { busy: boolean; onLoad: () => void }) {
  const lookNext = useLookNext()
  if (!lookNext) return <ClassicLoadMore busy={busy} onClick={onLoad} />
  return (
    <div style={{ padding: '0 18px 12px' }}>
      <LoadMore hasMore busy={busy} onLoad={onLoad} />
    </div>
  )
}

function ListEmpty({ tab }: { tab: InboxTab }) {
  return (
    <div data-list-empty className="tw:flex tw:h-full tw:flex-col">
      <StateView
        state="empty"
        size="page"
        icon={<InboxIcon aria-hidden />}
        title={tab === 'updates' ? 'No updates yet' : 'Nothing needs you right now'}
        message={
          tab === 'updates'
            ? 'When someone mentions you, shares something with you or your work changes, it appears here.'
            : 'Questions from your agents, approvals and access requests land here when they need you.'
        }
      />
    </div>
  )
}

function EmptyPane({
  text,
  link,
}: {
  text: PaneText
  link?: { label: string; onClick: () => void }
}) {
  return (
    <StateView
      state="empty"
      size="page"
      icon={<InboxIcon aria-hidden />}
      title={text.title}
      message={text.message}
      action={
        link && (
          <Button type="button" variant="secondary" size="small" onClick={link.onClick}>
            {link.label}
          </Button>
        )
      }
      hint={<KeyHints hints={listKeyHints} />}
    />
  )
}

export interface PaneText {
  title: string
  message?: string
}

export function emptyPaneText({
  tab,
  isAdmin,
  needsYou,
  updatesUnread,
  fixing = 0,
}: {
  tab: InboxTab
  isAdmin: boolean
  needsYou: number
  updatesUnread: number
  fixing?: number
}): PaneText {
  if (tab === 'updates')
    return updatesUnread > 0
      ? {
          title: `${cappedCount(updatesUnread)} unread ${pluralWord(updatesUnread, 'update')}`,
          message: 'Pick one to read it here.',
        }
      : { title: 'Pick an update to see it here' }
  const shared =
    isAdmin && fixing > 0
      ? 'Needs fixing is shared with other admins and doesn’t count toward your number.'
      : null
  if (needsYou <= 0)
    return shared
      ? { title: 'Nothing needs you right now', message: shared }
      : { title: 'Nothing needs you right now' }
  const title = `${cappedCount(needsYou)} ${pluralWord(needsYou, 'needs', 'need')} you`
  return { title, message: shared ?? 'Pick one to act on it here.' }
}

export function firstInboxTab(
  needsYouTotal: number | undefined,
  updates: { pages: { items: unknown[] }[] } | undefined,
  updatesFailed: boolean,
  fixing = 0,
): InboxTab | null {
  if (needsYouTotal === undefined) return null
  if (needsYouTotal > 0 || fixing > 0 || updatesFailed) return 'needs_you'
  if (!updates) return null
  return updates.pages.some((page) => page.items.length > 0) ? 'updates' : 'needs_you'
}

export interface InboxPageProps {
  api: ApiClient
  routes: PaneRoute[]
  search: InboxSearch
  onSearch: (next: InboxSearch, replace?: boolean) => void
  onLeave: (href: string) => void
  isAdmin?: boolean
  agentProfiles: boolean
}

export function InboxPage({
  api,
  routes,
  search,
  onSearch,
  onLeave,
  isAdmin = false,
  agentProfiles,
}: InboxPageProps) {
  const client = useMemo(() => notificationsApi(api), [api])
  const queryClient = useQueryClient()
  const narrow = useNarrow(SPLIT_QUERY)
  const phone = useNarrow(PHONE_QUERY)
  const refocus = useRef<string | null>(null)
  const rows = useRef<Map<string, HTMLElement>>(new Map())
  const openId = search.item
  const router = useRouter()

  const needs = useNeedsYou(
    api,
    isAdmin,
    { refetchInterval: REFRESH_MS, staleTime: inboxTiming.staleMs },
    { agentProfiles },
  )
  const focusOrder = useRef<string[]>([])
  const focusNext = useCallback((id: string) => {
    const ids = focusOrder.current
    const at = ids.indexOf(id)
    const active = document.activeElement
    const row = rows.current.get(id)
    const wrap = row?.closest('li')
    if (at < 0 || !active || !(wrap?.contains(active) || row === active)) return
    const next = ids[at + 1] ?? ids[at - 1]
    if (!next) return
    rows.current.get(next)?.focus()
  }, [])
  const resolve = useInboxResolve({ api, onFocusNext: focusNext })
  const needsYou = needs.notifications
  const updates = useInfiniteQuery({
    queryKey: UPDATES,
    queryFn: ({ pageParam }) => client.list('updates', pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchInterval: REFRESH_MS,
    staleTime: inboxTiming.staleMs,
  })
  const counts = needs.counts
  const firstTab = useRef<InboxTab | null>(null)
  if (firstTab.current === null)
    firstTab.current = firstInboxTab(
      needs.total,
      updates.data,
      updates.isError,
      isAdmin ? (counts.data?.needs_fixing ?? 0) + needs.group.counts.signal : 0,
    )
  const decidingTab = !search.tab && firstTab.current === null
  const tab: InboxTab = search.tab ?? firstTab.current ?? 'needs_you'
  const bellAt = counts.dataUpdatedAt
  const refetchCounts = counts.refetch
  const refreshedAt = Math.max(needsYou.dataUpdatedAt, updates.dataUpdatedAt)
  const listStamps = useRef({ needs: 0, updates: 0 })
  useEffect(() => {
    const before = listStamps.current
    const changedAfterLoad =
      (before.needs > 0 && needsYou.dataUpdatedAt !== before.needs) ||
      (before.updates > 0 && updates.dataUpdatedAt !== before.updates)
    listStamps.current = { needs: needsYou.dataUpdatedAt, updates: updates.dataUpdatedAt }
    if (!changedAfterLoad) return
    if (Date.now() - bellAt < inboxTiming.staleMs) return
    void refetchCounts({ cancelRefetch: false })
  }, [needsYou.dataUpdatedAt, updates.dataUpdatedAt, refetchCounts, bellAt])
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
    meta: { success: { inPlace: true } },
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
    refreshTimer.current = setTimeout(() => {
      void queryClient.invalidateQueries({ queryKey: ['notifications'] })
      void queryClient.invalidateQueries({ queryKey: SIGNALS_KEY })
    }, REFRESH_DEBOUNCE_MS)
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
    meta: { success: { inPlace: true } },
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
        marked ? `Marked ${pluralize(marked, 'update', 'updates')} as read` : 'No unread updates',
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
    const note = takeHandledNote()
    toast(
      'Handled · moved to Updates',
      'success',
      note ? { description: note.text, ...(note.action ? { action: note.action } : {}) } : {},
    )
  }, [needsRows, updateRows, openId, tab, pinned])
  const needsWithPinned = useMemo(() => {
    if (!pinned || needsRows.some((row) => row.id === pinned.item.id)) return needsRows
    const next = [...needsRows]
    next.splice(Math.min(pinned.index, next.length), 0, pinned.item)
    return next
  }, [needsRows, pinned])
  const resolvedGone = resolve.gone
  const visibleNeeds = useMemo(
    () => needsWithPinned.filter((item) => !hidden.has(item.id) && !resolvedGone.has(item.id)),
    [needsWithPinned, hidden, resolvedGone],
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
  const openFlags = useOpenAgentFlags(api, tab === 'needs_you')
  const severity = useCallback(
    (item: NotificationItem) =>
      item.kind === 'agent_flag' && item.target_id
        ? flagSeverity(openFlags.data?.get(item.target_id))
        : undefined,
    [openFlags.data],
  )
  const groups = useMemo(
    () =>
      groupRows(shown, display, isNew, now, {
        sections,
        held: pinned ? { id: pinned.item.id, at: pinned.at } : undefined,
        severity: tab === 'needs_you' ? severity : undefined,
      }),
    [shown, display, isNew, now, sections, pinned, tab, severity],
  )

  const leadItems =
    tab === 'needs_you' && types.length === 0 && needs.group.state === 'ready'
      ? needs.group.items
      : []
  const schedules = needs.summary.schedules
  const leadAction = (item: (typeof leadItems)[number], rowKey: string) => {
    if (item.kind !== 'agent') return undefined
    const { fix, schedules: asking } = agentFix(item.agent.id, schedules)
    return (
      <LeadResolve
        api={api}
        rowKey={rowKey}
        name={item.title}
        fix={fix}
        link={item.action}
        scheduleIds={asking.map((schedule) => schedule.id)}
        resolve={resolve}
        onLeave={onLeave}
      />
    )
  }
  const leadHref = (rowKey: string) =>
    router.buildLocation({ to: '/inbox', search: { ...search, item: rowKey } }).href
  const openLead = (rowKey: string, replace = false) =>
    onSearch({ ...search, item: rowKey }, replace)
  const lead: InboxLeadGroup[] = LEAD_GROUPS.map(({ key, label, kind }) => ({
    key,
    label,
    rows: leadItems
      .filter((item) => item.kind === kind && !resolvedGone.has(`lead:${item.id}`))
      .map((item) => {
        const rowKey = `lead:${item.id}`
        const opens = item.kind === 'signal'
        return {
          key: rowKey,
          href: item.action.href,
          open: opens ? (replace?: boolean) => openLead(rowKey, replace) : undefined,
          node: (
            <InboxLeadRow
              item={item}
              now={now}
              phone={phone}
              action={leadAction(item, rowKey)}
              selected={opens ? openId === rowKey : undefined}
              onOpen={opens ? () => openLead(rowKey) : undefined}
              paneHref={opens ? leadHref(rowKey) : undefined}
            />
          ),
        }
      }),
  })).filter((group) => group.rows.length > 0)

  const [folded, toggleGroup] = useFoldedGroups()
  const leadOrder = lead
    .filter((group) => !folded.has(group.key))
    .flatMap((group) => group.rows.map((row) => ({ id: row.key, href: row.href, open: row.open })))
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
  focusOrder.current = [...leadOrder.map((row) => row.id), ...order.map((item) => item.id)]
  const selected = openId
    ? (needsRows.find((item) => item.id === openId) ??
      updateRows.find((item) => item.id === openId))
    : undefined
  const signalOpen = isSignalRowId(openId)
  const selectedSignal = signalOpen
    ? needs.group.items.find(
        (item): item is SignalDay => item.kind === 'signal' && `lead:${item.id}` === openId,
      )
    : undefined
  const [heldSignal, setHeldSignal] = useState(selectedSignal)
  if (
    selectedSignal &&
    (selectedSignal.id !== heldSignal?.id ||
      selectedSignal.action.href !== heldSignal.action.href ||
      selectedSignal.signal.failed !== heldSignal.signal.failed)
  )
    setHeldSignal(selectedSignal)
  const shownSignal =
    selectedSignal ??
    (heldSignal && !needs.signalsFailed && `lead:${heldSignal.id}` === openId
      ? heldSignal
      : undefined)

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
    [client, dropFromCache, unhide, queryClient],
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
    [client, patchRead, refetchCounts, queryClient],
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
    [openId, close, commitRemoval, unhide],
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
    [tab, remove, setRead],
  )
  const copyLink = useCallback((item: NotificationItem) => {
    void copyText(itemLink(item), {
      copied: 'Link copied',
      failed: 'Could not copy the link. Open the notification and copy it from the address bar.',
    })
  }, [])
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
      toast(`Deleted ${pluralize(deleted, 'read update', 'read updates')}`, 'success')
    },
    onError: (error: Error) => {
      setConfirmDelete(false)
      fail(error)
    },
  })

  useInboxKeys({
    order,
    lead: leadOrder,
    follow: onLeave,
    openId,
    rows: rows.current,
    open,
    close,
    paused: menu.open,
    actions,
    decide: (item, decision) => {
      if (tab !== 'needs_you' || inlineKind(item) !== 'access') return false
      resolve.decide(item, decision)
      return true
    },
  })

  const setTab = (value: string) =>
    onSearch(value === 'updates' ? { tab: 'updates' } : { tab: 'needs_you' }, false)
  const selection: FacetSelection = { type: types }
  const setSelection = (next: FacetSelection) => onSearch(withTypes(search, next.type ?? []), true)

  const query = tab === 'updates' ? updates : needsYou
  const listError = query.error
  const cellState: CellState = { isNew, needsYouTab: tab === 'needs_you', phone }

  const listBody =
    query.isPending || decidingTab ? (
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
    ) : groups.length === 0 && lead.length === 0 && types.length > 0 ? (
      <>
        <StateView
          state="nothing_found"
          message={`Nothing of type ${types.join(' or ')} in ${query.hasNextPage ? 'what is loaded of ' : ''}${tab === 'updates' ? 'Updates' : 'Needs you'}.`}
        />
        {query.hasNextPage && (
          <MoreRows busy={query.isFetchingNextPage} onLoad={() => void query.fetchNextPage()} />
        )}
      </>
    ) : groups.length === 0 && lead.length === 0 ? (
      query.hasNextPage ? (
        <MoreRows busy={query.isFetchingNextPage} onLoad={() => void query.fetchNextPage()} />
      ) : narrow ? (
        <ListEmpty tab={tab} />
      ) : null
    ) : (
      <InboxList
        search={search}
        lead={lead}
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
        leaving={resolve.leaving}
        rowAction={(item) =>
          tab === 'needs_you' && inlineKind(item) ? (
            <NotificationResolve api={api} item={item} resolve={resolve} />
          ) : undefined
        }
        severity={severity}
        flagAgent={(item) =>
          item.kind === 'agent_flag' && item.target_id
            ? openFlags.data?.get(item.target_id)?.agent
            : undefined
        }
        rowBelow={(item) =>
          resolve.answering === item.id ? (
            <div style={{ padding: '0 18px' }}>
              <InlineAnswer
                label={`Answer: ${item.title}`}
                busy={resolve.busy.has(item.id)}
                onSend={(text) => resolve.answer(item, text)}
                onCancel={() => resolve.setAnswering(null)}
              />
            </div>
          ) : tab === 'needs_you' && inlineKind(item) === 'access' ? (
            <div className="tw:ml-14 tw:pr-3 tw:pb-1">
              <RequestNotice api={api} item={item} />
            </div>
          ) : null
        }
        footer={
          query.hasNextPage ? (
            <MoreRows busy={query.isFetchingNextPage} onLoad={() => void query.fetchNextPage()} />
          ) : undefined
        }
      />
    )

  const hiddenUnread = updateRows.filter(
    (item) => hidden.has(item.id) && !item.read_at && !item.resolved_at,
  ).length
  const updatesUnread = Math.max(0, (counts.data?.updates_unread ?? 0) - hiddenUnread)
  const listedIds = new Set([
    ...needsRows.filter((item) => !item.upkeep).map((item) => item.id),
    ...leadItems.filter((item) => item.kind === 'agent').map((item) => `lead:${item.id}`),
  ])
  const resolvedListed = [...resolve.leaving].filter((id) => listedIds.has(id)).length
  const needsYouCount = Math.max(0, (needs.total ?? counts.data?.needs_you ?? 0) - resolvedListed)
  const bell = counts.data
  useEffect(() => {
    if (!bell || resolvedListed === 0) return
    syncRailBadge({
      needs_you: needsYouCount,
      needs_you_new: bell.needs_you_new,
      updates_unread: bell.updates_unread,
    })
  }, [bell, resolvedListed, needsYouCount])
  const list = (
    <div data-pane="list" style={LIST_STYLE}>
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
        <div style={{ padding: '8px 18px' }}>
          <FacetChips
            facets={[TYPE_FACET]}
            selection={selection}
            onChange={setSelection}
            onEdit={(key) => menu.openAt(key)}
          />
        </div>
      )}
      <div
        className="inbox-list"
        style={
          phone ? { ...LIST_SCROLL_STYLE, paddingBottom: PHONE_SCROLL_PADDING } : LIST_SCROLL_STYLE
        }
      >
        {listBody}
      </div>
      <p className="tw:sr-only" aria-live="polite">
        {selected ? `Opened: ${selected.title}` : shownSignal ? `Opened: ${shownSignal.title}` : ''}
      </p>
    </div>
  )

  const pane = signalOpen ? (
    <SignalPane
      key={openId}
      day={shownSignal}
      cleared={!selectedSignal && !!shownSignal}
      loading={
        needs.group.state === 'loading' ||
        needsYou.isPending ||
        (isAdmin && needs.summary.signals === undefined)
      }
      failed={needs.signalsFailed}
      onRetry={() => void queryClient.refetchQueries({ queryKey: SIGNALS_KEY })}
      routes={routes}
      fullScreen={narrow}
      onClose={close}
      onLeave={onLeave}
    />
  ) : openId ? (
    <InboxPane
      api={api}
      item={selected}
      loading={needsYou.isPending || updates.isPending}
      content={selected ? paneContent(selected, routes) : { kind: 'summary' }}
      fullScreen={narrow}
      agentProfiles={agentProfiles}
      now={now}
      onClose={close}
      onOpenPage={(item, href) => openPage.mutate({ item, href })}
      onMarkRead={markReadNow}
      onRemove={remove}
      onLeave={onLeave}
      find={search.find}
      onChanged={refreshNotifications}
    />
  ) : null

  const allClear =
    !narrow &&
    !decidingTab &&
    !query.isPending &&
    !query.isError &&
    groups.length === 0 &&
    lead.length === 0 &&
    !query.hasNextPage &&
    types.length === 0
  const empty = allClear ? (
    <ListEmpty tab={tab} />
  ) : counts.data && !decidingTab && (tabRows.length > 0 || lead.length > 0) ? (
    <EmptyPane
      link={
        tab === 'updates' && updatesUnread === 0 && needsYouCount > 0
          ? {
              label: `${cappedCount(needsYouCount)} ${pluralWord(needsYouCount, 'needs', 'need')} you`,
              onClick: () => setTab('needs_you'),
            }
          : undefined
      }
      text={emptyPaneText({
        tab,
        isAdmin,
        needsYou: needsYouCount,
        updatesUnread,
        fixing: counts.data?.needs_fixing ?? 0,
      })}
    />
  ) : null
  return (
    <>
      <SplitView list={list} pane={pane} empty={empty} />
      <RowMenu target={rowMenu} actions={actions} onClose={() => setRowMenu(null)} />
      <RowSheet item={sheetItem} actions={actions} onClose={() => setSheetItem(null)} />
      {confirmDelete && (
        <ConfirmAction
          open={confirmDelete}
          title="Delete all read updates?"
          body={`This deletes ${updates.hasNextPage ? 'every read update, including ones not loaded yet' : pluralize(readUpdateCount, 'read update', 'read updates')}. Unread updates and work that needs you are kept.`}
          confirmLabel="Delete"
          busyLabel="Deleting…"
          busy={deleteRead.isPending}
          onCancel={() => setConfirmDelete(false)}
          onConfirm={() => deleteRead.mutate()}
        />
      )}
    </>
  )
}
