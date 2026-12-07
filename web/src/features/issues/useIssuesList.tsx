import { keepPreviousData, useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { humanError } from '../../api/errorMessages'
import {
  SidePanel,
  ViewTabs,
  type FacetSelection,
  type IndexHeader,
  type IndexPageProps,
  type IndexPageSingle,
  type IndexServerSearch,
  type PrimaryAction,
} from '../../patterns'
import { listSearch, useUrlSearchTerm } from '../../patterns/listState'
import { toast } from '../../patterns/toast'
import {
  DETAIL_REFRESH_MS,
  LIST_REFRESH_MS,
  type IssueQueueLoader,
  type IssueQueuePage,
  type IssuesClient,
} from './api'
import { issueColumns, type IssueViewer } from './columns'
import {
  ISSUE_ORDERINGS,
  availableFilters,
  issueFacets,
  keptFilters,
  narrowedBeyondStatus,
  queueFilters,
  queueOrder,
  readStatusParam,
  rememberLabels,
  statusParam,
  statusRequest,
  statusSelection,
  type IssueFacetLabels,
  type IssueFilterKey,
} from './issueFacets'
import {
  IssueDetailSheetBody,
  issueDetailSubtitle,
  issueDetailTitle,
  type IssueDetailSheetBodyProps,
} from './IssueDetailSheet'
import { useIssueParticipantsPanel } from './IssueParticipantsPanel'
import type { IssueDetail, IssueQueueRow } from './types'
import { useCommentComposer } from './useCommentComposer'
import { useIssueResponderPanel } from './useIssueResponderPanel'

export interface IssuesSearch {
  report?: string
  q?: string
  status?: string
  f?: Record<string, string[]>
  order?: 'created'
}

export function validateIssuesSearch(raw: Record<string, unknown>): IssuesSearch {
  const { q, f } = listSearch(raw)
  const status = readStatusParam(raw.status)
  return {
    ...(typeof raw.report === 'string' && raw.report !== '' ? { report: raw.report } : {}),
    ...(q ? { q } : {}),
    ...(status ? { status } : {}),
    ...(f ? { f } : {}),
    ...(raw.order === 'created' ? { order: 'created' as const } : {}),
  }
}

export function listStateOf(
  search: IssuesSearch,
  keys: readonly IssueFilterKey[],
): Pick<IssuesSearch, 'q' | 'status' | 'f' | 'order'> {
  const f = keptFilters(search.f, keys)
  return {
    ...(search.q ? { q: search.q } : {}),
    ...(search.status ? { status: search.status } : {}),
    ...(f ? { f } : {}),
    ...(search.order ? { order: search.order } : {}),
  }
}

export interface IssuesListSource {
  key: string
  load: IssueQueueLoader
}

export interface IssuesListViews {
  items: { id: string; label: string; href: string }[]
  active: string
  onSelect: (id: string) => void
}

export interface IssuesListPanel {
  viewer: (detail: IssueDetail | undefined) => IssueViewer
  actions: (detail: IssueDetail | undefined, responderPanel: ReactNode) => ReactNode
  responder?: { trackedNotice?: boolean; onReassigned?: () => void }
  sheet?: Pick<IssueDetailSheetBodyProps, 'onEscalate' | 'escalating' | 'onReportNew'>
}

export interface IssuesListConfig {
  client: IssuesClient
  queryBase: readonly string[]
  search: IssuesSearch
  update: (patch: Partial<IssuesSearch>) => void
  source: IssuesListSource
  filters: readonly IssueFilterKey[]
  header: Omit<IndexHeader, 'count'>
  views?: (known: { responderQueue: boolean }) => IssuesListViews
  notice?: (page: IssueQueuePage | undefined) => ReactNode
  primaryAction?: PrimaryAction
  searchPlaceholder: string
  table: { basePath: string; viewer?: IssueViewer; showTeam?: boolean }
  messages: { loading: string; empty: ReactNode }
  panel: IssuesListPanel
}

type ListProps = Omit<IndexPageSingle<IssueQueueRow>, 'search'> &
  Pick<IndexPageProps<IssueQueueRow>, 'header' | 'primaryAction' | 'views' | 'notice'>

function loadedRows(pages: IssueQueuePage[] | undefined): IssueQueueRow[] | undefined {
  if (!pages) return undefined
  const seen = new Set<string>()
  return pages
    .flatMap((page) => page.rows)
    .filter((row) => (seen.has(row.id) ? false : (seen.add(row.id), true)))
}

export function useIssuesList(config: IssuesListConfig): {
  props: ListProps
  search: IndexServerSearch
  body: ReactNode
} {
  const { client, queryBase, search, update, source, table, panel } = config
  const queryClient = useQueryClient()
  const { term, setTerm, committed } = useUrlSearchTerm('q', { search })
  const clearing = term === '' && committed !== ''
  const statuses = useMemo(() => statusSelection(search.status), [search.status])
  const requested = useMemo(() => statusRequest(search.status), [search.status])
  const openId = search.report
  const q = search.q
  const [served, setServed] = useState<{ source: string; keys: readonly IssueFilterKey[] }>()
  const offered = served?.source === source.key ? served.keys : config.filters
  const filters = useMemo(() => queueFilters(search.f, offered), [search.f, offered])
  const order = queueOrder(search.order)

  const openReport = (id: string | null) => update({ report: id ?? undefined })

  const list = useInfiniteQuery({
    queryKey: [...queryBase, 'list', source.key, requested, q ?? '', filters, order],
    queryFn: ({ pageParam }) => source.load({ statuses: requested, q, filters, order }, pageParam),
    initialPageParam: 0,
    getNextPageParam: (last) => last.nextOffset,
    refetchInterval: LIST_REFRESH_MS,
    placeholderData: keepPreviousData,
  })
  const pages = list.data?.pages
  const first = pages?.[0]
  const [seenLabels] = useState<IssueFacetLabels>(() => new Map())
  rememberLabels(seenLabels, first?.facets)
  if (first?.facets && !list.isPlaceholderData) {
    const keys = availableFilters(config.filters, first.facets)
    if (served?.source !== source.key || keys.join() !== served.keys.join())
      setServed({ source: source.key, keys })
  }
  const selection: FacetSelection = {
    ...keptFilters(search.f, offered),
    status: statuses,
  }
  const setSelection = (next: FacetSelection) => {
    const { status: picked, ...rest } = next
    update({
      status: statusParam(picked),
      f: keptFilters(rest, offered),
    })
  }
  const rows = useMemo(() => loadedRows(pages), [pages])
  const loaded = rows ?? []
  const total = pages?.[pages.length - 1]?.total

  const [responderQueue, setResponderQueue] = useState(false)
  if (first && first.responderQueue !== responderQueue) setResponderQueue(first.responderQueue)

  const refresh = useCallback(
    () => queryClient.invalidateQueries({ queryKey: queryBase }),
    [queryClient, queryBase],
  )

  const detail = useQuery({
    queryKey: [...queryBase, 'detail', openId],
    queryFn: () => client.detail(openId!),
    enabled: openId !== undefined,
    refetchInterval: DETAIL_REFRESH_MS,
  })

  const participantsPanel = useIssueParticipantsPanel(client, detail.data, refresh, () =>
    openReport(null),
  )
  const responderPanel = useIssueResponderPanel(client, detail.data, refresh, panel.responder)

  const composer = useCommentComposer({
    issueId: openId,
    postComment: client.comment,
    onChanged: refresh,
    toast,
    repliesClosed: detail.data?.replies_open === false,
    maxUploadBytes: detail.data?.max_upload_bytes,
  })

  const failedFirst = list.isLoadingError
  const failedNext = list.isFetchNextPageError
  const failure = list.error ? 'Failed to load: ' + humanError(list.error) : undefined
  useEffect(() => {
    if (failure && !failedNext) toast(failure, 'error')
  }, [failure, failedNext])

  const showCategory = first?.categorizes ?? loaded.some((r) => Boolean(r.external_category))
  const views = config.views?.({ responderQueue })

  const props: ListProps = {
    header: { ...config.header, count: 'auto' },
    notice: config.notice?.(first),
    views: views ? (
      <ViewTabs views={views.items} activeId={views.active} onSelect={views.onSelect} />
    ) : undefined,
    facets: {
      label: 'Filter reports',
      list: issueFacets(first?.facets, offered, selection, seenLabels, table.viewer ?? 'admin'),
      selection,
      onChange: setSelection,
      noun: 'report',
    },
    display: {
      ordering: {
        items: ISSUE_ORDERINGS,
        value: order,
        onChange: (id) => update({ order: id === 'created' ? 'created' : undefined }),
      },
      changed: order !== 'activity',
      onReset: () => update({ order: undefined }),
    },
    primaryAction: config.primaryAction,
    query: {
      data: rows,
      isPending: list.isPending || (clearing && loaded.length === 0),
      isError: failedFirst,
      error: list.error,
      refetch: list.refetch,
      stale: list.isPlaceholderData,
      narrowed: narrowedBeyondStatus(q, filters, statuses, first?.facets),
      total,
      truncated: list.hasNextPage,
      more: list.hasNextPage
        ? {
            busy: list.isFetchingNextPage,
            auto: !failedNext,
            error: failedNext,
            onLoad: () => void list.fetchNextPage(),
          }
        : undefined,
    },
    body: {
      columns: issueColumns(showCategory, {
        basePath: table.basePath,
        viewer: table.viewer,
        showTeam: table.showTeam ?? loaded.some((r) => r.responder != null),
        showTicket: first?.categorizes === true || loaded.some((r) => Boolean(r.external_key)),
        onOpen: (r) => openReport(r.id),
      }),
      rowKey: (r: IssueQueueRow) => r.id,
      onRowActivate: (r: IssueQueueRow) => openReport(r.id),
      tableExtraClassName: 'iss-table',
      messages: {
        loading: config.messages.loading,
        empty: config.messages.empty,
        failed: failedFirst ? failure : undefined,
      },
    },
  }

  const body = (
    <SidePanel
      open={openId !== undefined}
      onOpenChange={(open) => !open && openReport(null)}
      title={issueDetailTitle(detail.data)}
      subtitle={issueDetailSubtitle(detail.data)}
    >
      <IssueDetailSheetBody
        detail={detail.data}
        loading={detail.isPending}
        failed={detail.isError ? detail : null}
        composer={composer}
        viewer={panel.viewer(detail.data)}
        participantsPanel={participantsPanel}
        onOpenReport={openReport}
        adminPanel={panel.actions(detail.data, responderPanel)}
        {...panel.sheet}
      />
    </SidePanel>
  )

  return {
    props,
    search: {
      label: 'Search reports',
      placeholder: config.searchPlaceholder,
      value: term,
      onChange: setTerm,
      server: true,
    },
    body,
  }
}
