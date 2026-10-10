import { Button, DropdownMenu, Select, Switch, ToggleGroup } from '@keboola/design'
import { EllipsisIcon } from '@keboola/design/icons'
import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from '@tanstack/react-query'
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from 'react'
import type { ApiClient } from '../../api/client'
import { ToastStack, useToasts } from '../../components/Toaster'
import { StateView } from '../../patterns'
import {
  DRAFT_PAGE_LIMIT,
  FINAL_SECTION_LIMIT,
  KEYS,
  WATCH_CHANNELS_PATH,
  artifactsPreviewApi,
  isNoDefaultChannel,
  type PreviewApi,
} from './api'
import { ArtifactRow } from './ArtifactRow'
import { Inspector } from './Inspector'
import { ListHeader } from './ListHeader'
import { NEW_REPORT_PATH } from '../artifacts-filters/api'
import { Explainer, NEW_ARTIFACT_PATH } from './Explainer'
import { FeedbackButton } from './FeedbackButton'
import { plural } from './format'
import { FilterTokens, SearchTokens, activeTokens } from './SearchTokens'
import { COLLECTION_TITLES, Sidebar, collectionOptions } from './Sidebar'
import {
  collectionOf,
  collectionScope,
  currentPageLink,
  filterQuery,
  listQuery,
  statusOf,
} from './state'
import { RADIUS, SIZES, SPACE, T, TYPE, ellipsis, type ColumnsMode } from './styles'
import type {
  ArtifactListPage,
  ArtifactRowData,
  Collection,
  InspectorPresentation,
  LayoutMode,
  PreviewSearch,
  RowActions,
  SortKey,
  StatusFilter,
} from './types'

export const WIDE_MIN = 960
export const MEDIUM_MIN = 760
const ROW_HEIGHT = 84
const SKELETON_ROWS = 4

type ListStatus = 'final' | 'draft' | 'trashed'

const SORT_LABELS: Record<SortKey, string> = {
  updated: 'Last edited',
  created: 'Created',
  title: 'Title',
  opens: 'Most opened',
}
const RELEVANCE = 'relevance'

export function layoutFor(width: number | null): LayoutMode {
  if (!width) return 'wide'
  if (width >= WIDE_MIN) return 'wide'
  if (width >= MEDIUM_MIN) return 'medium'
  return 'narrow'
}

function useContentWidth(ref: { current: HTMLElement | null }): number | null {
  const [width, setWidth] = useState<number | null>(null)
  useEffect(() => {
    const el = ref.current
    if (!el || typeof ResizeObserver === 'undefined') return
    setWidth(el.getBoundingClientRect().width || null)
    const observer = new ResizeObserver((entries) => {
      const next = entries[0]?.contentRect.width
      if (typeof next === 'number') setWidth(next || null)
    })
    observer.observe(el)
    return () => observer.disconnect()
  }, [ref])
  return width
}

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
    queryKey: [...KEYS.all, 'paged', listQuery(search, status, limit, 0)],
    queryFn: ({ pageParam }) => api.list(listQuery(search, status, limit, pageParam)),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => {
      const loaded = pages.reduce((n, p) => n + p.data.length, 0)
      return loaded < last.total ? loaded : undefined
    },
    enabled,
  })
}

function rowsOf(data: InfiniteData<ArtifactListPage> | undefined): ArtifactRowData[] {
  return data?.pages.flatMap((p) => p.data) ?? []
}

function SkeletonRows({ count }: { count: number }) {
  return (
    <ul
      aria-busy="true"
      aria-label="Loading artifacts"
      style={{ margin: 0, padding: 0, listStyle: 'none' }}
    >
      {Array.from({ length: count }, (_, i) => (
        <li
          key={i}
          aria-hidden="true"
          style={{
            height: ROW_HEIGHT,
            boxSizing: 'border-box',
            padding: `${SPACE.md}px ${SPACE.lg}px`,
            borderBottom: `1px solid ${T.borderLight}`,
            display: 'flex',
            flexDirection: 'column',
            gap: SPACE.sm,
            justifyContent: 'center',
          }}
        >
          <div style={{ height: 14, width: '42%', borderRadius: 4, background: T.surfaceDim }} />
          <div style={{ height: 12, width: '68%', borderRadius: 4, background: T.surfaceDim }} />
          <div style={{ height: 12, width: '24%', borderRadius: 4, background: T.surfaceDim }} />
        </li>
      ))}
    </ul>
  )
}

interface GroupLabelProps {
  glyph: string
  label: string
  count: number | undefined
  action?: ReactNode
}

function GroupLabel({ glyph, label, count, action }: GroupLabelProps) {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'baseline',
        gap: SPACE.sm,
        padding: `${SPACE.md}px ${SPACE.lg}px ${SPACE.xs}px`,
      }}
    >
      <h2 style={{ ...TYPE.sectionLabel, display: 'flex', gap: 6, margin: 0 }}>
        <span aria-hidden="true">{glyph}</span>
        <span>{label}</span>
        {count !== undefined && <span style={{ fontWeight: 400 }}>{count}</span>}
      </h2>
      <span style={{ marginLeft: 'auto' }}>{action}</span>
    </div>
  )
}

interface ArtifactsPreviewPageProps {
  client: ApiClient
  search: PreviewSearch
  onSearch: (next: PreviewSearch) => void
  currentUserId: string | null
  isAdmin?: boolean
}

export function ArtifactsPreviewPage({
  client,
  search,
  onSearch,
  currentUserId,
  isAdmin = false,
}: ArtifactsPreviewPageProps) {
  const api = useMemo(() => artifactsPreviewApi(client), [client])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const collection = collectionOf(search)
  const status = statusOf(search)
  const trash = collection === 'trash'
  const patch = (next: Partial<PreviewSearch>) => onSearch({ ...search, ...next, sel: undefined })

  const rootRef = useRef<HTMLDivElement | null>(null)
  const searchRef = useRef<HTMLInputElement | null>(null)
  const rowEls = useRef(new Map<string, HTMLElement>())
  const width = useContentWidth(rootRef)
  const layout = layoutFor(width)
  const narrow = layout === 'narrow'
  const [overflowPanel, setOverflowPanel] = useState<'feedback' | 'explainer' | null>(null)
  const moreRef = useRef<HTMLButtonElement | null>(null)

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
    queryKey: [...KEYS.all, 'final-top', listQuery(search, 'final', FINAL_SECTION_LIMIT, 0)],
    queryFn: () => api.list(listQuery(search, 'final', FINAL_SECTION_LIMIT, 0)),
    enabled: showFinalSection,
  })
  const finals = usePaged(api, search, 'final', DRAFT_PAGE_LIMIT, !trash && status === 'final')
  const drafts = usePaged(api, search, 'draft', DRAFT_PAGE_LIMIT, !trash && status !== 'final')
  const trashed = usePaged(api, search, 'trashed', DRAFT_PAGE_LIMIT, trash)

  const visible = useMemo<ArtifactRowData[]>(
    () => [
      ...(finalTop.data?.data ?? []),
      ...rowsOf(finals.data),
      ...rowsOf(drafts.data),
      ...rowsOf(trashed.data),
    ],
    [finalTop.data, finals.data, drafts.data, trashed.data],
  )
  const selectedRow = search.sel ? visible.find((r) => r.id === search.sel) : undefined

  const refresh = () => queryClient.invalidateQueries({ queryKey: KEYS.all })
  const [needsChannel, setNeedsChannel] = useState(false)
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

  const focusRow = useCallback((id: string) => {
    const el = rowEls.current.get(id)
    if (!el) return
    const target = el.matches('button, a, [tabindex]')
      ? el
      : el.querySelector<HTMLElement>('button, a, [tabindex]')
    target?.focus()
  }, [])

  const closeInspector = useCallback(() => {
    const id = search.sel
    onSearch({ ...search, sel: undefined })
    if (id) setTimeout(() => focusRow(id), 0)
  }, [search, onSearch, focusRow])

  const inspectorOpen = Boolean(search.sel)
  const inlineInspector = layout === 'wide' && inspectorOpen
  const presentation: InspectorPresentation =
    layout === 'wide' ? 'inline' : layout === 'medium' ? 'sheet' : 'fullscreen'
  const columns: ColumnsMode = layout === 'narrow' || inlineInspector ? 'compact' : 'full'

  useEffect(() => {
    if (search.sel) rowEls.current.get(search.sel)?.scrollIntoView?.({ block: 'nearest' })
  }, [search.sel])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return
      const target = event.target instanceof HTMLElement ? event.target : document.body
      const typing = target.closest(
        'input, textarea, select, [contenteditable="true"], [role="textbox"], [role="combobox"], [role="listbox"]',
      )
      if (typing) return
      if (event.key === '/') {
        event.preventDefault()
        searchRef.current?.focus()
        return
      }
      if (event.key === 'Escape') {
        if (search.sel) closeInspector()
        return
      }
      if (target.closest('[role="dialog"], [role="menu"]')) return
      const idle = target === document.body || target === document.documentElement
      const inList =
        target.closest('[data-pane="list"]') !== null &&
        target.closest('[role="switch"], [role="radio"], [role="radiogroup"]') === null
      if (!idle && !inList) return
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        if (visible.length === 0) return
        event.preventDefault()
        const at = visible.findIndex((r) => r.id === search.sel)
        const step = event.key === 'ArrowDown' ? 1 : -1
        const next = visible[at < 0 ? (step > 0 ? 0 : visible.length - 1) : at + step]
        if (!next) return
        const inRow = [...rowEls.current.values()].some((el) => el.contains(document.activeElement))
        onSearch({ ...search, sel: next.id })
        if (inRow) setTimeout(() => focusRow(next.id), 0)
        return
      }
      if (event.key === 'Enter' && target === document.body && selectedRow?.url) {
        event.preventDefault()
        window.location.assign(selectedRow.url)
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [search, visible, selectedRow, onSearch, closeInspector, focusRow])

  const actions: RowActions = {
    onSelect: (id) => onSearch({ ...search, sel: id }),
    onOpen: (row) => {
      if (row.url) window.location.assign(row.url)
    },
    onWatch: (row) => watch.mutate(row),
    onCopyLink: copyLink,
    onTopic: (topic) => patch({ topic }),
  }

  const renderRow = (row: ArtifactRowData) => (
    <ArtifactRow
      key={row.id}
      row={row}
      columns={columns}
      selected={row.id === search.sel}
      currentUserId={currentUserId}
      actions={actions}
      rowRef={(el: HTMLElement | null) => {
        if (el) rowEls.current.set(row.id, el)
        else rowEls.current.delete(row.id)
      }}
    />
  )

  const list = (rows: ArtifactRowData[]) => (
    <ul role="list" style={{ margin: 0, padding: 0, listStyle: 'none' }}>
      {rows.map(renderRow)}
    </ul>
  )

  const loadMore = (q: ReturnType<typeof usePaged>) =>
    q.hasNextPage && (
      <div style={{ padding: SPACE.md, textAlign: 'center' }}>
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
      sort: search.sort,
      live: search.live,
    })

  const emptyFor = (kind: ListStatus): ReactNode => {
    if (refined) {
      return (
        <StateView
          state="nothing_found"
          message={
            search.q
              ? `Nothing matched “${search.q}” in ${COLLECTION_TITLES[collection]}.`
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
    if (kind === 'final') {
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
            <Button size="small" onClick={() => window.location.assign(NEW_ARTIFACT_PATH)}>
              New artifact
            </Button>
          }
        />
      )
    }
    return <StateView state="empty" message={`Nothing in ${COLLECTION_TITLES[collection]} yet.`} />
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

  const pagedBody = (q: ReturnType<typeof usePaged>, kind: ListStatus) => {
    const rows = rowsOf(q.data)
    return (
      <>
        {q.isError && failed}
        {q.isPending && !q.isError && <SkeletonRows count={SKELETON_ROWS} />}
        {!q.isPending && !q.isError && rows.length === 0 && emptyFor(kind)}
        {rows.length > 0 && list(rows)}
        {loadMore(q)}
      </>
    )
  }

  const finalCount = facets.data?.status.final
  const draftCount = facets.data?.status.draft
  const finalRows = finalTop.data?.data ?? []
  const finalTotal = finalTop.data?.total ?? finalCount ?? 0
  const draftRows = rowsOf(drafts.data)

  const allBody = () => {
    if (finalTop.isError || drafts.isError) return failed
    const loading = finalTop.isPending || drafts.isPending
    if (loading) return <SkeletonRows count={SKELETON_ROWS} />
    if (finalRows.length === 0 && draftRows.length === 0) return emptyFor('draft')
    return (
      <>
        {finalRows.length > 0 && (
          <section aria-label="Final">
            <GroupLabel glyph="✓" label="Final" count={finalTotal} action={undefined} />
            {list(finalRows)}
            {finalTotal > FINAL_SECTION_LIMIT && (
              <div style={{ padding: `${SPACE.xs}px ${SPACE.lg}px` }}>
                <Button
                  type="button"
                  variant="invisible"
                  size="small"
                  style={{ color: T.link }}
                  onClick={() => patch({ status: 'final' })}
                >
                  Show all {finalTotal} final →
                </Button>
              </div>
            )}
          </section>
        )}
        {draftRows.length > 0 && (
          <section aria-label="Drafts">
            <GroupLabel glyph="✎" label="Drafts" count={drafts.data?.pages[0]?.total} />
            {list(draftRows)}
            {loadMore(drafts)}
          </section>
        )}
      </>
    )
  }

  const body = trash
    ? pagedBody(trashed, 'trashed')
    : status === 'final'
      ? pagedBody(finals, 'final')
      : status === 'draft'
        ? pagedBody(drafts, 'draft')
        : allBody()

  const total = trash
    ? (facets.data?.status.trashed ?? trashed.data?.pages[0]?.total)
    : facets.data
      ? facets.data.status.final + facets.data.status.draft
      : undefined

  const madeByAgents = allFacets.data?.made_by_my_agents ?? 0
  const sortValue: string = search.sort ?? (search.q ? RELEVANCE : 'updated')
  const sortItems = [
    ...(search.q ? [{ value: RELEVANCE, label: 'Best match' }] : []),
    ...(Object.keys(SORT_LABELS) as SortKey[]).map((value) => ({
      value,
      label: SORT_LABELS[value],
    })),
  ]
  const hasStrip = Boolean(search.q) || activeTokens(search).length > 0

  const paneStyle: CSSProperties = { minWidth: 0 }

  const sendFeedback = (fb: { vote: -1 | 1; comment?: string | null }) => feedback.mutateAsync(fb)

  const titleBlock = (
    <div
      style={{
        display: 'flex',
        alignItems: 'baseline',
        gap: SPACE.sm,
        minWidth: 0,
        flex: '0 1 auto',
      }}
    >
      <h1 style={{ ...TYPE.pageTitle, margin: 0, ...ellipsis }}>{COLLECTION_TITLES[collection]}</h1>
      {total !== undefined && (
        <span style={{ ...TYPE.meta, flex: 'none' }} aria-label={plural(total, 'artifact')}>
          {total}
        </span>
      )}
    </div>
  )

  const newArtifact = (
    <>
      <Button
        size="small"
        variant="outline"
        onClick={() => window.location.assign(NEW_REPORT_PATH)}
      >
        New report
      </Button>
      <Button size="small" onClick={() => window.location.assign(NEW_ARTIFACT_PATH)}>
        New artifact
      </Button>
    </>
  )

  const setPanel = (panel: 'feedback' | 'explainer') => (open: boolean) => {
    setOverflowPanel(open ? panel : null)
    if (!open) setTimeout(() => moreRef.current?.focus(), 0)
  }

  const moreMenu = (
    <div style={{ position: 'relative', flex: 'none' }}>
      <DropdownMenu>
        <DropdownMenu.Trigger asChild>
          <Button
            ref={moreRef}
            type="button"
            variant="outline"
            size="small"
            aria-label="More"
            style={{ gap: SPACE.xs }}
          >
            <EllipsisIcon size={14} aria-hidden="true" />
            More
          </Button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Content
          align="end"
          onCloseAutoFocus={(event) => {
            if (overflowPanel) event.preventDefault()
          }}
        >
          <DropdownMenu.Item onSelect={() => setOverflowPanel('feedback')}>
            Feedback
          </DropdownMenu.Item>
          <DropdownMenu.Item onSelect={() => setOverflowPanel('explainer')}>
            What artifacts are for
          </DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu>
      <FeedbackButton
        anchorOnly
        open={overflowPanel === 'feedback'}
        onOpenChange={setPanel('feedback')}
        initial={state.data?.my_feedback}
        onSend={sendFeedback}
      />
      <Explainer
        anchorOnly
        open={overflowPanel === 'explainer'}
        onOpenChange={setPanel('explainer')}
      />
    </div>
  )

  const searchField = (
    <SearchTokens
      search={search}
      facets={collectionFacets.data}
      onChange={patch}
      inputRef={searchRef}
    />
  )

  const header = narrow ? (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: SPACE.sm,
        boxSizing: 'border-box',
        padding: `${SPACE.sm}px ${SPACE.lg}px`,
        borderBottom: `1px solid ${T.border}`,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: SPACE.sm }}>
        {titleBlock}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: SPACE.sm,
            flex: 'none',
            marginLeft: 'auto',
          }}
        >
          {newArtifact}
          {moreMenu}
        </div>
      </div>
      <div style={{ minWidth: 0 }}>{searchField}</div>
    </div>
  ) : (
    <div
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        alignItems: 'center',
        gap: SPACE.md,
        minHeight: SIZES.headerMinHeight,
        boxSizing: 'border-box',
        padding: `${SPACE.sm}px ${SPACE.lg}px`,
        borderBottom: `1px solid ${T.border}`,
      }}
    >
      {titleBlock}
      {searchField}
      <div style={{ display: 'flex', alignItems: 'center', gap: SPACE.sm, flex: 'none' }}>
        <Explainer />
        <FeedbackButton initial={state.data?.my_feedback} onSend={sendFeedback} />
        {newArtifact}
      </div>
    </div>
  )

  const toolbar = (
    <div
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: SPACE.md,
        minHeight: SIZES.toolbarMinHeight,
        boxSizing: 'border-box',
        padding: `${SPACE.xs}px ${SPACE.lg}px`,
        borderBottom: `1px solid ${T.borderLight}`,
      }}
    >
      {trash ? (
        <span />
      ) : (
        <ToggleGroup
          type="single"
          size="small"
          aria-label="Status"
          value={status}
          style={{ background: T.surfaceDim, borderRadius: RADIUS.item, padding: 2 }}
          onValueChange={(next) => {
            if (next === 'all' || next === 'final' || next === 'draft')
              patch({ status: next as StatusFilter })
          }}
        >
          {(
            [
              ['all', 'All', total],
              ['final', 'Final', finalCount],
              ['draft', 'Drafts', draftCount],
            ] as const
          ).map(([value, label, count]) => (
            <ToggleGroup.Item
              key={value}
              value={value}
              style={
                status === value
                  ? { background: T.surface, boxShadow: T.shadowSm, fontWeight: 600 }
                  : undefined
              }
            >
              {label} {count !== undefined && count}
            </ToggleGroup.Item>
          ))}
        </ToggleGroup>
      )}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: SPACE.lg,
          ...(narrow ? { flex: '1 1 100%', justifyContent: 'space-between' } : null),
        }}
      >
        <Switch
          size="small"
          checked={Boolean(search.live)}
          onCheckedChange={(on) => patch({ live: on || undefined })}
        >
          Live data
        </Switch>
        <span style={{ display: 'flex', alignItems: 'center', gap: SPACE.sm }}>
          <span style={TYPE.meta}>Sort</span>
          <Select
            aria-label="Sort by"
            sizing="small"
            items={sortItems}
            value={sortValue}
            onValueChange={(next) => {
              const isDefault = next === RELEVANCE || (next === 'updated' && !search.q)
              patch({ sort: isDefault ? undefined : (next as SortKey) })
            }}
          />
        </span>
      </div>
    </div>
  )

  const strip = hasStrip && (
    <div
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        alignItems: 'center',
        gap: SPACE.sm,
        padding: `${SPACE.sm}px ${SPACE.lg}px`,
        borderBottom: `1px solid ${T.borderLight}`,
      }}
    >
      {search.q && (
        <span style={TYPE.body}>
          Searching in {COLLECTION_TITLES[collection]} · {plural(total ?? 0, 'result')}
        </span>
      )}
      <FilterTokens search={search} facets={collectionFacets.data} onChange={patch} />
    </div>
  )

  const narrowSelector = narrow && (
    <div
      style={{ padding: `${SPACE.sm}px ${SPACE.lg}px`, borderBottom: `1px solid ${T.borderLight}` }}
    >
      <Select
        aria-label="Collection"
        sizing="small"
        items={collectionOptions(collection, madeByAgents, isAdmin)}
        value={collection}
        onValueChange={(next) =>
          patch({
            view: next as Collection,
            status: undefined,
            topic: undefined,
            owner: undefined,
            agent: undefined,
            label: undefined,
          })
        }
      />
    </div>
  )

  const inspector = search.sel && (
    <Inspector
      key={search.sel}
      id={search.sel}
      row={selectedRow}
      api={api}
      currentUserId={currentUserId}
      presentation={presentation}
      onClose={closeInspector}
      onWatch={(r) => watch.mutate(r)}
      onCopyLink={copyLink}
      onChanged={() => {
        void refresh()
      }}
      needsChannel={needsChannel}
    />
  )

  return (
    <div ref={rootRef} style={{ fontFamily: T.font, minWidth: 0 }}>
      <p style={{ ...TYPE.meta, margin: `0 0 ${SPACE.sm}px` }}>
        {narrow ? 'New Artifacts page' : 'You are trying the new Artifacts page'} ·{' '}
        <a href={currentPageLink(search)} style={{ color: T.link }}>
          {narrow ? 'Back to current' : 'Back to the current page'}
        </a>
      </p>
      <div
        style={{
          display: 'flex',
          alignItems: 'stretch',
          background: T.surface,
          border: `1px solid ${T.border}`,
          borderRadius: RADIUS.panel,
          minHeight: 560,
        }}
      >
        {!narrow && (
          <aside
            data-pane="sidebar"
            style={{
              flex: 'none',
              width: SIZES.sidebar,
              boxSizing: 'border-box',
              padding: SPACE.md,
              background: T.surfaceDim,
              borderRight: `1px solid ${T.border}`,
              borderRadius: `${RADIUS.panel}px 0 0 ${RADIUS.panel}px`,
            }}
          >
            <Sidebar
              collection={collection}
              search={search}
              collectionFacets={collectionFacets.data}
              allFacets={allFacets.data}
              currentUserId={currentUserId}
              admin={isAdmin}
              onChange={(next) => patch(next)}
            />
          </aside>
        )}
        <div style={{ ...paneStyle, flex: 1, display: 'flex', flexDirection: 'column' }}>
          {header}
          <div style={{ flex: 1, display: 'flex', alignItems: 'stretch', minWidth: 0 }}>
            <main
              data-pane="list"
              style={{ ...paneStyle, flex: 1, display: 'flex', flexDirection: 'column' }}
            >
              {narrowSelector}
              {toolbar}
              {strip}
              <ListHeader columns={columns} />
              {needsChannel && (
                <div role="alert" style={{ ...TYPE.body, padding: `${SPACE.sm}px ${SPACE.lg}px` }}>
                  Watching needs a place to send updates first.{' '}
                  <a href={WATCH_CHANNELS_PATH} style={{ color: T.link }}>
                    Set up a watch channel
                  </a>
                </div>
              )}
              <div style={{ flex: 1, minWidth: 0 }}>{body}</div>
            </main>
            {inlineInspector && (
              <aside
                data-pane="inspector"
                style={{
                  flex: 'none',
                  width: SIZES.inspector,
                  boxSizing: 'border-box',
                  borderLeft: `1px solid ${T.border}`,
                  borderRadius: `0 0 ${RADIUS.panel}px 0`,
                  background: T.surface,
                }}
              >
                <div
                  style={{
                    position: 'sticky',
                    top: 0,
                    alignSelf: 'start',
                    maxHeight: '100vh',
                    display: 'flex',
                    flexDirection: 'column',
                  }}
                >
                  {inspector}
                </div>
              </aside>
            )}
          </div>
        </div>
      </div>
      {!inlineInspector && inspector}
      <ToastStack toasts={toasts} />
    </div>
  )
}
