import { Button, ToggleGroup } from '@keboola/design'
import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from '@tanstack/react-query'
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { ToastStack, useToasts } from '../../components/Toaster'
import { PageHeader, StateView } from '../../patterns'
import {
  DRAFT_PAGE_LIMIT,
  FINAL_SECTION_LIMIT,
  KEYS,
  WATCH_CHANNELS_PATH,
  isNoDefaultChannel,
  artifactsPreviewApi,
  type PreviewApi,
} from './api'
import { ArtifactRow, ROW_GRID, rowColumns } from './ArtifactRow'
import { FeedbackButton } from './FeedbackButton'
import { plural } from './format'
import { Inspector } from './Inspector'
import { SearchTokens } from './SearchTokens'
import { Sidebar } from './Sidebar'
import {
  collectionOf,
  collectionScope,
  currentPageLink,
  filterQuery,
  listQuery,
  statusOf,
} from './state'
import type {
  ArtifactListPage,
  ArtifactRowData,
  Collection,
  PreviewSearch,
  StatusFilter,
} from './types'
import type { ApiClient } from '../../api/client'

const MUTED = { color: 'var(--ds-text-secondary)' }

const TITLES: Record<Collection, string> = {
  all: 'All I can see',
  mine: 'My work',
  shared: 'Shared with me',
  watching: 'Watching',
  agents: 'Made by my agents',
  trash: 'Trash',
}

type ListStatus = 'final' | 'draft' | 'trashed'

function usePaged(
  api: PreviewApi,
  search: PreviewSearch,
  status: ListStatus,
  limit: number,
  enabled: boolean,
) {
  return useInfiniteQuery<
    ArtifactListPage,
    Error,
    InfiniteData<ArtifactListPage>,
    readonly unknown[],
    number
  >({
    queryKey: [...KEYS.all, 'paged', status, limit, filterQuery(search)],
    queryFn: ({ pageParam }) => api.list(listQuery(search, status, limit, pageParam)),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => {
      const loaded = pages.reduce((n, p) => n + p.data.length, 0)
      return loaded < last.total ? loaded : undefined
    },
    enabled,
  })
}

const NARROW_QUERY = '(max-width: 900px)'

function useNarrow(): boolean {
  const query = () =>
    typeof window.matchMedia === 'function' && window.matchMedia(NARROW_QUERY).matches
  const [narrow, setNarrow] = useState(query)
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return
    const list = window.matchMedia(NARROW_QUERY)
    const onChange = () => setNarrow(list.matches)
    list.addEventListener?.('change', onChange)
    return () => list.removeEventListener?.('change', onChange)
  }, [])
  return narrow
}

function rowsOf(data: InfiniteData<ArtifactListPage> | undefined): ArtifactRowData[] {
  return data?.pages.flatMap((p) => p.data) ?? []
}

interface SectionProps {
  title?: string
  total: number | undefined
  action?: ReactNode
  children: ReactNode
}

function Section({ title, total, action, children }: SectionProps) {
  return (
    <section aria-label={title} className="tw:mb-6">
      {title && (
        <div className="tw:mb-1 tw:flex tw:items-baseline tw:gap-2">
          <h2 className="tw:text-sm tw:font-semibold">{title}</h2>
          {total !== undefined && (
            <span className="tw:text-sm" style={MUTED}>
              {total}
            </span>
          )}
          <span className="tw:ml-auto">{action}</span>
        </div>
      )}
      {children}
    </section>
  )
}

interface ArtifactsPreviewPageProps {
  client: ApiClient
  search: PreviewSearch
  onSearch: (next: PreviewSearch) => void
  currentUserId: string | null
}

export function ArtifactsPreviewPage({
  client,
  search,
  onSearch,
  currentUserId,
}: ArtifactsPreviewPageProps) {
  const api = useMemo(() => artifactsPreviewApi(client), [client])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const collection = collectionOf(search)
  const status = statusOf(search)
  const trash = collection === 'trash'
  const patch = (next: Partial<PreviewSearch>) => onSearch({ ...search, ...next, sel: undefined })

  const state = useQuery({
    queryKey: KEYS.state,
    queryFn: api.previewState,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    retry: false,
  })

  useEffect(() => {
    api.recordVisit().catch(() => undefined)
  }, [api])

  const scope = collectionScope(collection)
  const filtered = filterQuery(search)
  const facets = useQuery({ queryKey: KEYS.facets(filtered), queryFn: () => api.facets(filtered) })
  const collectionFacets = useQuery({
    queryKey: KEYS.facets(scope),
    queryFn: () => api.facets(scope),
  })
  const everything = collectionScope('all')
  const allFacets = useQuery({
    queryKey: KEYS.facets(everything),
    queryFn: () => api.facets(everything),
  })

  const showFinalSection = !trash && status === 'all'
  const finalTop = useQuery({
    queryKey: [...KEYS.all, 'final-top', filtered],
    queryFn: () => api.list(listQuery(search, 'final', FINAL_SECTION_LIMIT, 0)),
    enabled: showFinalSection,
  })
  const finals = usePaged(api, search, 'final', DRAFT_PAGE_LIMIT, !trash && status === 'final')
  const drafts = usePaged(api, search, 'draft', DRAFT_PAGE_LIMIT, !trash && status !== 'final')
  const trashed = usePaged(api, search, 'trashed', DRAFT_PAGE_LIMIT, trash)

  const visible: ArtifactRowData[] = [
    ...(finalTop.data?.data ?? []),
    ...rowsOf(finals.data),
    ...rowsOf(drafts.data),
    ...rowsOf(trashed.data),
  ]
  const selectedRow = search.sel ? visible.find((r) => r.id === search.sel) : undefined

  const refresh = () => queryClient.invalidateQueries({ queryKey: KEYS.all })
  const [needsChannel, setNeedsChannel] = useState(false)
  const narrow = useNarrow()
  const fail = (error: unknown) =>
    isNoDefaultChannel(error)
      ? setNeedsChannel(true)
      : toast(error instanceof Error ? error.message : 'Something went wrong', 'error')

  const watch = useMutation({
    mutationFn: (row: ArtifactRowData) =>
      row.i_watch ? api.unwatch(row.id) : api.watch(row.id).then(() => undefined),
    onSuccess: (_data, row) => {
      setNeedsChannel(false)
      toast(row.i_watch ? 'Stopped watching' : 'Watching', 'success')
      return refresh()
    },
    onError: fail,
  })
  const tags = useMutation({
    mutationFn: (args: { id: string; body: { add?: string[]; remove?: string[] } }) =>
      api.setTags(args.id, args.body),
    onSuccess: refresh,
    onError: fail,
  })
  const feedback = useMutation({
    mutationFn: api.sendFeedback,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: KEYS.state }),
  })

  const copyLink = (row: ArtifactRowData) => {
    const href = row.url ? new URL(row.url, window.location.origin).toString() : ''
    if (!href || !navigator.clipboard) return toast('No link to copy', 'error')
    navigator.clipboard
      .writeText(href)
      .then(() => toast('Link copied', 'success'))
      .catch(fail)
  }

  const renderRow = (row: ArtifactRowData) => (
    <ArtifactRow
      key={row.id}
      row={row}
      currentUserId={currentUserId}
      selected={row.id === search.sel}
      onSelect={(id) => onSearch({ ...search, sel: id })}
      onTopic={(topic) => patch({ topic })}
      onWatch={(r) => watch.mutate(r)}
      onCopyLink={copyLink}
      compact={narrow}
    />
  )

  const list = (rows: ArtifactRowData[]) => (
    <ul role="list" className="tw:m-0 tw:list-none tw:p-0">
      {rows.map(renderRow)}
    </ul>
  )

  const loadMore = (q: ReturnType<typeof usePaged>) =>
    q.hasNextPage && (
      <div className="tw:py-3 tw:text-center">
        <Button
          type="button"
          variant="outline"
          size="small"
          disabled={q.isFetchingNextPage}
          onClick={() => q.fetchNextPage()}
        >
          Load more
        </Button>
      </div>
    )

  const refined = Boolean(search.q || search.topic || search.owner || search.agent || search.label)
  const clearRefinements = () =>
    onSearch({
      view: search.view,
      status: search.status,
    })

  const emptyFor = (kind: ListStatus): ReactNode => {
    if (refined) {
      return (
        <StateView
          state="nothing_found"
          message={
            search.q
              ? `Nothing matched “${search.q}” in ${TITLES[collection]}.`
              : 'Nothing matches these filters.'
          }
          action={
            <Button type="button" size="small" variant="outline" onClick={clearRefinements}>
              Clear filters
            </Button>
          }
        />
      )
    }
    if (kind === 'final' && status === 'all') {
      return (
        <StateView
          state="empty"
          message="No final documents yet."
          action={
            <Button
              type="button"
              size="small"
              variant="outline"
              onClick={() => patch({ status: 'draft' })}
            >
              View drafts
            </Button>
          }
        />
      )
    }
    if (kind === 'trashed') return <StateView state="empty" message="Trash is empty." />
    if (collection === 'all') {
      return (
        <StateView
          state="empty"
          message="No artifacts yet. Publish your first one."
          action={
            <Button size="small" onClick={() => window.location.assign('/artifacts?new=1')}>
              New artifact
            </Button>
          }
        />
      )
    }
    return <StateView state="empty" message={`Nothing in ${TITLES[collection]} yet.`} />
  }

  const failed = (
    <StateView
      state="failed"
      message="The artifact list could not be loaded."
      action={
        <Button type="button" size="small" variant="outline" onClick={() => refresh()}>
          Try again
        </Button>
      }
    />
  )

  const pagedSection = (q: ReturnType<typeof usePaged>, kind: ListStatus, title?: string) => {
    const rows = rowsOf(q.data)
    const total = q.data?.pages[0]?.total
    return (
      <Section title={title} total={title ? total : undefined}>
        {q.isError && failed}
        {q.isPending && !q.isError && <StateView state="loading" message="Loading artifacts…" />}
        {!q.isPending && !q.isError && rows.length === 0 && emptyFor(kind)}
        {rows.length > 0 && list(rows)}
        {loadMore(q)}
      </Section>
    )
  }

  const finalCount = facets.data?.status.final
  const draftCount = facets.data?.status.draft
  const finalTotal = finalTop.data?.total ?? finalCount ?? 0

  const body = (() => {
    if (trash) return pagedSection(trashed, 'trashed')
    if (status === 'final') return pagedSection(finals, 'final')
    if (status === 'draft') return pagedSection(drafts, 'draft')
    return (
      <>
        <Section
          title="Final"
          total={finalTop.data?.total}
          action={
            finalTotal > FINAL_SECTION_LIMIT && (
              <Button
                type="button"
                variant="invisible"
                size="small"
                onClick={() => patch({ status: 'final' })}
              >
                Show all {finalTotal} final
              </Button>
            )
          }
        >
          {finalTop.isError && failed}
          {finalTop.isPending && !finalTop.isError && (
            <StateView state="loading" message="Loading artifacts…" />
          )}
          {finalTop.data && finalTop.data.data.length === 0 && emptyFor('final')}
          {finalTop.data && finalTop.data.data.length > 0 && list(finalTop.data.data)}
        </Section>
        {pagedSection(drafts, 'draft', 'Drafts')}
      </>
    )
  })()

  const total = trash
    ? (facets.data?.status.trashed ?? trashed.data?.pages[0]?.total)
    : facets.data
      ? facets.data.status.final + facets.data.status.draft
      : undefined

  return (
    <div>
      <PageHeader
        title={TITLES[collection]}
        subtitle={total === undefined ? undefined : plural(total, 'artifact')}
        actions={
          <>
            <FeedbackButton
              initial={state.data?.my_feedback}
              onSend={(body) => feedback.mutateAsync(body)}
            />
            <Button size="small" onClick={() => window.location.assign('/artifacts?new=1')}>
              New artifact
            </Button>
          </>
        }
      />
      <p className="tw:mb-4 tw:text-sm" style={MUTED}>
        You are trying the new Artifacts page ·{' '}
        <a href={currentPageLink(search)}>Back to the current page</a>
      </p>
      <div
        className="tw:grid tw:gap-8"
        style={{ gridTemplateColumns: narrow ? 'minmax(0,1fr)' : '220px minmax(0,1fr)' }}
      >
        <aside>
          <Sidebar
            collection={collection}
            search={search}
            collectionFacets={collectionFacets.data}
            allFacets={allFacets.data}
            onChange={(next) => patch(next)}
          />
        </aside>
        <main className="tw:min-w-0">
          <SearchTokens search={search} facets={collectionFacets.data} onChange={patch} />
          {search.q && (
            <p className="tw:mt-2 tw:text-sm" style={MUTED}>
              Searching in {TITLES[collection]} · {plural(total ?? 0, 'result')}
            </p>
          )}
          {!trash && (
            <div className="tw:my-4">
              <ToggleGroup
                type="single"
                size="small"
                aria-label="Status"
                value={status}
                onValueChange={(next) => {
                  if (next === 'all' || next === 'final' || next === 'draft')
                    patch({ status: next as StatusFilter })
                }}
              >
                <ToggleGroup.Item value="all">All {total !== undefined && total}</ToggleGroup.Item>
                <ToggleGroup.Item value="final">
                  Final {finalCount !== undefined && finalCount}
                </ToggleGroup.Item>
                <ToggleGroup.Item value="draft">
                  Drafts {draftCount !== undefined && draftCount}
                </ToggleGroup.Item>
              </ToggleGroup>
            </div>
          )}
          <div
            aria-hidden="true"
            className={`${ROW_GRID} tw:border-b tw:px-3 tw:py-2 tw:text-xs tw:font-semibold tw:uppercase`}
            style={{ ...MUTED, ...rowColumns(narrow), borderColor: 'var(--ds-border)' }}
          >
            <span>Name</span>
            {!narrow && <span>Owner</span>}
            {!narrow && <span>Access</span>}
            <span>Edited</span>
          </div>
          {needsChannel && (
            <div role="alert" className="tw:my-3 tw:text-sm">
              Watching needs a place to send updates first.{' '}
              <a href={WATCH_CHANNELS_PATH}>Set up a watch channel</a>
            </div>
          )}
          {body}
        </main>
      </div>
      {search.sel && (
        <Inspector
          key={search.sel}
          id={search.sel}
          row={selectedRow}
          api={api}
          currentUserId={currentUserId}
          onClose={() => onSearch({ ...search, sel: undefined })}
          onTag={(id, tagBody) => tags.mutate({ id, body: tagBody })}
          onWatch={(r) => watch.mutate(r)}
          onCopyLink={copyLink}
          needsChannel={needsChannel}
        />
      )}
      <ToastStack toasts={toasts} />
    </div>
  )
}
