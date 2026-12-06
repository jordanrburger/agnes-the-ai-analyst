import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { humanError } from '../../api/errorMessages'
import {
  ExclusiveFacetFilter,
  SidePanel,
  ViewTabs,
  type ExclusiveFacet,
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
  IssueDetailSheetBody,
  issueDetailSubtitle,
  issueDetailTitle,
  type IssueDetailSheetBodyProps,
} from './IssueDetailSheet'
import { useIssueParticipantsPanel } from './IssueParticipantsPanel'
import type { IssueDetail, IssueQueueRow, IssueQueueStatus } from './types'
import { useCommentComposer } from './useCommentComposer'
import { useIssueResponderPanel } from './useIssueResponderPanel'

export interface IssuesSearch {
  report?: string
  q?: string
  status?: 'resolved' | 'all'
}

export function validateIssuesSearch(raw: Record<string, unknown>): IssuesSearch {
  const { q } = listSearch(raw)
  return {
    ...(typeof raw.report === 'string' && raw.report !== '' ? { report: raw.report } : {}),
    ...(q ? { q } : {}),
    ...(raw.status === 'resolved' || raw.status === 'all' ? { status: raw.status } : {}),
  }
}

const DEFAULT_ISSUE_STATUS: IssueQueueStatus = 'active'

const STATUS_FACET: ExclusiveFacet = {
  key: 'status',
  label: 'Filter by status',
  options: [
    { value: 'active', label: 'Open' },
    { value: 'resolved', label: 'Resolved' },
    { value: 'all', label: 'All' },
  ],
  defaultValue: DEFAULT_ISSUE_STATUS,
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
  const status = search.status ?? DEFAULT_ISSUE_STATUS
  const openId = search.report
  const q = search.q

  const openReport = (id: string | null) => update({ report: id ?? undefined })

  const list = useInfiniteQuery({
    queryKey: [...queryBase, 'list', source.key, status, q ?? ''],
    queryFn: ({ pageParam }) => source.load(status, q, pageParam),
    initialPageParam: 0,
    getNextPageParam: (last) => last.nextOffset,
    refetchInterval: LIST_REFRESH_MS,
  })
  const pages = list.data?.pages
  const first = pages?.[0]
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
    filter: (
      <ExclusiveFacetFilter
        facet={STATUS_FACET}
        value={status}
        onChange={(next) =>
          update({ status: next === 'resolved' || next === 'all' ? next : undefined })
        }
      />
    ),
    primaryAction: config.primaryAction,
    query: {
      data: rows,
      isPending: list.isPending || (clearing && loaded.length === 0),
      isError: failedFirst,
      error: list.error,
      refetch: list.refetch,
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
