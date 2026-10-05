import { Button, ButtonInline, SearchInput, Toaster, TooltipProvider, toast } from '@keboola/design'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { Activity } from '@keboola/design/icons'
import {
  FacetChips,
  FacetFilter,
  FacetToggle,
  FilterTabs,
  IndexBody,
  StateView,
  useFacetMenu,
} from '../../patterns'
import { applyFacets, type FacetSelection } from '../../patterns/facets'
import { isNoDefaultChannel } from '../artifacts-preview/api'
import { FeedbackButton } from '../artifacts-preview/FeedbackButton'
import { plural } from '../artifacts-preview/format'
import { T } from '../artifacts-preview/styles'
import type { ArtifactRowData, FacetQuery } from '../artifacts-preview/types'
import { KEYS, NEW_ARTIFACT_PATH, WATCHES_PATH, artifactsFiltersApi, type FiltersApi } from './api'
import { ArtifactCard, columns, openHref, type RowContext } from './columns'
import {
  DesignSystemsList,
  NewDesignSystemPanel,
  matchesDesignSystem,
  type DesignSystemRow,
} from './DesignSystems'
import { NewMenu, SortMenu } from './Menus'
import { PlacesNav, type PlaceCounts, type TagCount } from './Places'
import { rowFacets } from './rowFacets'
import {
  PLACE_DESCRIPTIONS,
  PLACE_TITLES,
  ROW_LIMIT,
  SORT_LABELS,
  STATUS_LABELS,
  clearFilters,
  currentPageLink,
  goToPlace,
  goToTag,
  isFiltered,
  isSentToMe,
  listQuery,
  placeOf,
  placeSearch,
  searchHref,
  selectionOf,
  sortOf,
  withSelection,
  type FiltersSearch,
  type Place,
} from './state'

const NARROW_QUERY = '(max-width: 760px)'
const TWO_COLUMN_MIN = 900
const NAV_WIDTH = 216
const COMPACT_TABLE_MAX = 1100
const SEARCH_DELAY_MS = 300

function useNarrow(): boolean {
  const [narrow, setNarrow] = useState(
    () => typeof window !== 'undefined' && window.matchMedia?.(NARROW_QUERY).matches === true,
  )
  useEffect(() => {
    const media = window.matchMedia?.(NARROW_QUERY)
    if (!media) return
    const update = () => setNarrow(media.matches)
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [])
  return narrow
}

function useWidth(ref: { current: HTMLElement | null }): number | null {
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

function useFacets(api: FiltersApi, query: FacetQuery, enabled = true) {
  return useQuery({
    queryKey: KEYS.facets(query),
    queryFn: () => api.facets(query),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
    enabled,
  })
}

export interface ArtifactsFiltersPageProps {
  client: ApiClient
  search: FiltersSearch
  currentUserId: string | null
  isAdmin: boolean
  onSearch: (next: FiltersSearch, options?: { replace?: boolean }) => void
}

export function ArtifactsFiltersPage({
  client,
  search,
  currentUserId: me,
  isAdmin,
  onSearch,
}: ArtifactsFiltersPageProps) {
  const api = useMemo(() => artifactsFiltersApi(client), [client])
  const queryClient = useQueryClient()
  const narrow = useNarrow()
  const rootRef = useRef<HTMLDivElement | null>(null)
  const width = useWidth(rootRef)
  const twoColumn = width === null || width >= TWO_COLUMN_MIN
  const compactTable = width !== null && width < COMPACT_TABLE_MAX
  const searchRef = useRef<HTMLInputElement | null>(null)
  const place = placeOf(search)
  const placeTitle = place === 'tag' && search.tag ? search.tag : PLACE_TITLES[place]
  const placeLede =
    place === 'tag'
      ? `Artifacts you tagged “${search.tag ?? ''}”. Only you see your tags.`
      : PLACE_DESCRIPTIONS[place]
  const sharedPlace = place === 'shared'
  const patch = (next: Partial<FiltersSearch>, options?: { replace?: boolean }) =>
    onSearch({ ...search, ...next }, options)

  const [draft, setDraft] = useState(search.q ?? '')
  const latestQ = useRef(search.q)
  latestQ.current = search.q
  const latestPatch = useRef(patch)
  const latestSort = useRef(search.sort)
  latestSort.current = search.sort
  latestPatch.current = patch
  useEffect(() => {
    const q = search.q ?? ''
    setDraft((d) => (d.trim() === q ? d : q))
  }, [search.q])
  useEffect(() => {
    const next = draft.trim()
    if (next === (latestQ.current ?? '')) return
    const timer = window.setTimeout(() => {
      if (next === (latestQ.current ?? '')) return
      latestPatch.current(
        next
          ? { q: next }
          : {
              q: undefined,
              sort: latestSort.current === 'relevance' ? undefined : latestSort.current,
            },
        { replace: true },
      )
    }, SEARCH_DELAY_MS)
    return () => window.clearTimeout(timer)
  }, [draft])

  const menu = useFacetMenu()
  const openMenu = useRef(menu.setOpen)
  openMenu.current = menu.setOpen
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      const typing =
        target?.isContentEditable ||
        ['INPUT', 'TEXTAREA', 'SELECT'].includes(target?.tagName ?? '') ||
        target?.closest('[role="menu"], [role="dialog"], [role="listbox"]') !== null
      if (typing || event.metaKey || event.ctrlKey || event.altKey) return
      if (!searchRef.current) return
      if (event.key === '/') {
        event.preventDefault()
        searchRef.current.focus()
      }
      if (event.key === 'f' || event.key === 'F') {
        event.preventDefault()
        openMenu.current(true)
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [])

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

  const allPlace = useFacets(api, { view: 'all', include_trashed: false })
  const minePlace = useFacets(api, { view: 'mine', include_trashed: false })
  const watchingPlace = useFacets(api, { view: 'all', include_trashed: false, watching: true })
  const instancePlace = useFacets(api, { view: 'instance', include_trashed: false }, isAdmin)
  const sharedPlaceQuery = listQuery({ view: 'shared' })
  const sharedPlaceList = useQuery({
    queryKey: KEYS.list(sharedPlaceQuery),
    queryFn: () => api.list(sharedPlaceQuery),
    staleTime: 30_000,
  })
  const sharedPlaceSent = sharedPlaceList.data?.data.filter(isSentToMe).length
  const sharedPlaceCount =
    sharedPlaceSent === undefined
      ? undefined
      : (sharedPlaceList.data?.total ?? 0) > ROW_LIMIT
        ? `${sharedPlaceSent}+`
        : sharedPlaceSent
  const tags: TagCount[] = allPlace.data?.my_labels ?? []
  const placeCounts: PlaceCounts = {
    tag: tags.find((t) => t.tag === search.tag)?.count,
    all: allPlace.data?.total,
    mine: minePlace.data?.total,
    shared: sharedPlaceCount,
    watching: watchingPlace.data?.total,
    instance: instancePlace.data?.total,
    trash: allPlace.data?.status.trashed,
  }

  const query = listQuery(search)
  const isDesignSystems = place === 'design-systems'
  const list = useQuery({
    queryKey: KEYS.list(query),
    queryFn: () => api.list(query),
    placeholderData: keepPreviousData,
    enabled: !isDesignSystems,
  })
  const designSystems = useQuery({
    queryKey: KEYS.designSystems,
    queryFn: api.designSystems,
    staleTime: 30_000,
  })
  const allDesignSystems: DesignSystemRow[] = designSystems.data?.data ?? []
  placeCounts['design-systems'] = designSystems.data?.data.length
  const designSystemRows = allDesignSystems.filter((row) => matchesDesignSystem(row, search.q))
  const examples = useQuery({
    queryKey: KEYS.designSystemExamples,
    queryFn: api.designSystemExamples,
    enabled: isAdmin && isDesignSystems,
    staleTime: Infinity,
    retry: false,
  })
  const installed = new Set(allDesignSystems.map((row) => row.slug))
  const missingExamples = (examples.data?.data ?? []).filter((e) => !installed.has(e.slug)).length
  const [newDesignSystemOpen, setNewDesignSystemOpen] = useState(false)
  const [newDesignSystemError, setNewDesignSystemError] = useState<string | null>(null)
  const loaded = list.data?.data ?? []
  const baseRows = sharedPlace ? loaded.filter(isSentToMe) : loaded
  const truncated = (list.data?.total ?? 0) > ROW_LIMIT
  const facets = rowFacets(me, place)
  const selection = selectionOf(search)
  const byStatus = (from: ArtifactRowData[], status = search.status) =>
    status && status !== 'trashed' ? from.filter((r) => r.status === status) : from
  const isLive = (row: ArtifactRowData) => Boolean(row.data_mode && row.data_mode !== 'none')
  const byLive = (from: ArtifactRowData[], live = search.live) =>
    live ? from.filter(isLive) : from
  const statusRows = byStatus(byLive(baseRows))
  const rows = applyFacets(statusRows, facets, selection)
  const total = rows.length
  const loading = list.isPending
  const settled = !loading && !list.isPlaceholderData
  const failed = list.isError
  const listError = list.error
  const invalidFilters =
    listError instanceof ApiError && (listError.status === 400 || listError.status === 422)
  const filtered = isFiltered(search)
  const nothingAtAll = settled && !failed && baseRows.length === 0 && !filtered && place === 'all'

  const facetRows = applyFacets(byLive(baseRows), facets, selection)
  const liveCount = loading
    ? undefined
    : applyFacets(byStatus(baseRows), facets, selection).filter(isLive).length
  const statusCounts = loading
    ? undefined
    : {
        final: facetRows.filter((r) => r.status === 'final').length,
        draft: facetRows.filter((r) => r.status === 'draft').length,
      }

  const placeCount = placeCounts[place]
  const ofTotal = typeof placeCount === 'number' ? placeCount : truncated ? undefined : total
  const headingCount =
    filtered && ofTotal !== undefined && ofTotal !== total
      ? `${total} of ${ofTotal}`
      : (ofTotal ?? total)

  const setSelection = (next: FacetSelection) => onSearch(withSelection(search, next))

  const relaxCandidates: { label: string; next: FiltersSearch; total: number }[] = [
    ...facets
      .filter((f) => (selection[f.key]?.length ?? 0) > 0)
      .map((f) => {
        const rest = { ...selection }
        delete rest[f.key]
        return {
          label: `“${f.label}: ${(selection[f.key] ?? []).join(', ')}”`,
          next: withSelection(search, rest),
          total: applyFacets(statusRows, facets, rest).length,
        }
      }),
    ...(search.live
      ? [
          {
            label: '“Live data”',
            next: { ...search, live: undefined },
            total: applyFacets(byStatus(baseRows), facets, selection).length,
          },
        ]
      : []),
    ...(search.status && search.status !== 'trashed'
      ? [
          {
            label: `“${STATUS_LABELS[search.status]}”`,
            next: { ...search, status: undefined },
            total: facetRows.length,
          },
        ]
      : []),
  ]
  const bestRelax = relaxCandidates.filter((c) => c.total > 0).sort((a, b) => b.total - a.total)[0]

  const createDesignSystem = useMutation({
    mutationFn: api.createDesignSystem,
    onSuccess: (created) => {
      setNewDesignSystemOpen(false)
      setNewDesignSystemError(null)
      toast.success(`Created ${created.name ?? created.slug}`, {
        description: 'Publish its first version with agnes design-system version.',
      })
      return queryClient.invalidateQueries({ queryKey: KEYS.designSystems })
    },
    onError: (error) =>
      setNewDesignSystemError(
        error instanceof ApiError && error.status === 409
          ? 'A design system with this short name already exists.'
          : error instanceof Error
            ? error.message
            : 'The design system could not be created.',
      ),
  })
  const importExamples = useMutation({
    mutationFn: api.importDesignSystemExamples,
    onSuccess: (result) => {
      toast.success(`Added ${plural(result.imported.length, 'starter design system')}`)
      return queryClient.invalidateQueries({ queryKey: KEYS.designSystems })
    },
    onError: (error) =>
      toast.error(error instanceof Error ? error.message : 'Something went wrong'),
  })
  const openNewDesignSystem = () => {
    setNewDesignSystemError(null)
    setNewDesignSystemOpen(true)
  }
  const [needsChannel, setNeedsChannel] = useState(false)
  const refresh = () => queryClient.invalidateQueries({ queryKey: KEYS.all })
  const fail = (error: unknown) => {
    if (isNoDefaultChannel(error)) setNeedsChannel(true)
    else toast.error(error instanceof Error ? error.message : 'Something went wrong')
  }
  const watch = useMutation({
    mutationFn: (row: ArtifactRowData) =>
      row.i_watch ? api.unwatch(row.id) : api.watch(row.id).then(() => undefined),
    onSuccess: (_d, row) => {
      setNeedsChannel(false)
      toast.success(row.i_watch ? 'Stopped watching' : 'Watching')
      return refresh()
    },
    onError: fail,
  })
  const setStatus = useMutation({
    mutationFn: ({ row, status }: { row: ArtifactRowData; status: 'final' | 'draft' }) =>
      api.patch(row.id, { status }),
    onSuccess: (_d, { status }) => {
      toast.success(status === 'final' ? 'Marked as final' : 'Reopened as draft')
      return refresh()
    },
    onError: fail,
  })
  const trash = useMutation({
    mutationFn: (row: ArtifactRowData) => api.trash(row.id),
    onSuccess: (_d, row) => {
      toast.success('Moved to trash', {
        description: 'Restoring it later makes it a draft again.',
        action: { label: 'Undo', onClick: () => restore.mutate(row) },
      })
      return refresh()
    },
    onError: fail,
  })
  const restore = useMutation({
    mutationFn: (row: ArtifactRowData) => api.restore(row.id),
    onSuccess: () => {
      toast.success('Restored as a draft')
      return refresh()
    },
    onError: fail,
  })
  const feedback = useMutation({
    mutationFn: api.sendFeedback,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: KEYS.state }),
  })
  const copyLink = (row: ArtifactRowData) => {
    let href: string
    try {
      href = row.url ? new URL(row.url, window.location.origin).toString() : ''
    } catch {
      href = ''
    }
    if (!href || !navigator.clipboard) return toast.error('No link to copy')
    navigator.clipboard
      .writeText(href)
      .then(() => toast.success('Link copied'))
      .catch(fail)
  }

  const ctx: RowContext = {
    me,
    activeTag: search.tag,
    onWatch: (row) => watch.mutate(row),
    onCopyLink: copyLink,
    onSetStatus: (row, status) => {
      if (!setStatus.isPending) setStatus.mutate({ row, status })
    },
    onTrash: (row) => {
      if (!trash.isPending) trash.mutate(row)
    },
    onRestore: (row) => {
      if (!restore.isPending) restore.mutate(row)
    },
  }

  const emptyState = (): { message: ReactNode; action?: ReactNode } => {
    if (filtered) {
      const what = search.q ? `Nothing matches “${search.q}”` : 'No artifacts match these filters'
      const where = truncated ? `among the first ${ROW_LIMIT} in ${placeTitle}` : `in ${placeTitle}`
      return {
        message: bestRelax
          ? `${what} ${where}. Removing ${bestRelax.label} would show ${plural(bestRelax.total, 'artifact')}.`
          : `${what} ${where}.${truncated ? ' Search to look through the rest.' : ''}`,
        action: (
          <span className="tw:flex tw:flex-wrap tw:justify-center tw:gap-2">
            {bestRelax && (
              <Button
                type="button"
                variant="primary"
                size="small"
                onClick={() => onSearch(bestRelax.next)}
              >
                Remove {bestRelax.label}
              </Button>
            )}
            <Button
              type="button"
              variant="outline"
              size="small"
              onClick={() => onSearch(clearFilters(search))}
            >
              Clear all filters
            </Button>
          </span>
        ),
      }
    }
    if (place === 'trash')
      return {
        message: 'Trash is empty. Artifacts you move to trash wait here until you restore them.',
      }
    if (place === 'watching')
      return {
        message:
          'You are not watching anything yet. Choose Watch in an artifact’s ⋯ menu to hear about new versions and comments.',
      }
    if (place === 'shared')
      return {
        message: truncated
          ? `None of the first ${ROW_LIMIT} artifacts shared with you were sent to you or your groups.`
          : 'Nothing has been sent to you or your groups yet. Artifacts everyone can open are in All I can see.',
        action: (
          <Button type="button" variant="outline" size="small" onClick={() => onSearch({})}>
            See all I can see
          </Button>
        ),
      }
    if (place === 'mine')
      return {
        message: 'You have not made any artifacts yet.',
        action: (
          <Button asChild variant="primary" size="small">
            <a href={NEW_ARTIFACT_PATH}>New artifact</a>
          </Button>
        ),
      }
    if (place === 'instance') return { message: 'No artifacts on this instance yet.' }
    if (place === 'tag')
      return {
        message: `Nothing you can open is tagged “${search.tag ?? ''}” right now.`,
        action: (
          <Button type="button" variant="outline" size="small" onClick={() => onSearch({})}>
            See all I can see
          </Button>
        ),
      }
    return {
      message:
        'No artifacts yet. An artifact is a document or page you or your assistant publish at a stable link, for others to read, comment on and build on.',
      action: (
        <Button asChild variant="primary" size="small">
          <a href={NEW_ARTIFACT_PATH}>New artifact</a>
        </Button>
      ),
    }
  }

  const messages = {
    loading: 'Loading artifacts…',
    empty: '',
    failed: invalidFilters ? (
      <>
        These filters could not be applied.{' '}
        <ButtonInline onClick={() => onSearch(clearFilters(search))}>Clear filters</ButtonInline>
      </>
    ) : (
      <>
        The artifact list could not be loaded.{' '}
        <ButtonInline onClick={refresh}>Try again</ButtonInline>
      </>
    ),
  }

  const footer = truncated ? (
    <p className="tw:mt-3 tw:text-sm" style={{ color: T.textMuted }}>
      Filters look at the first {ROW_LIMIT} artifacts here by{' '}
      {SORT_LABELS[sortOf(search)].toLowerCase()}. Search to reach the rest.
    </p>
  ) : undefined

  const body = () => {
    const ready = failed ? 'failed' : loading ? 'loading' : 'ready'
    if (ready === 'ready' && total === 0) {
      const { message, action } = emptyState()
      return (
        <StateView state={filtered ? 'nothing_found' : 'empty'} message={message} action={action} />
      )
    }
    return (
      <IndexBody<ArtifactRowData>
        columns={columns(ctx, compactTable)}
        rows={rows}
        rowKey={(r) => r.id}
        state={ready}
        messages={messages}
        view={narrow ? 'cards' : 'table'}
        card={(row) => <ArtifactCard row={row} ctx={ctx} />}
        onRowActivate={(row) => window.location.assign(openHref(row))}
        footer={footer}
      />
    )
  }

  const nav = (
    <PlacesNav
      active={place}
      activeTag={search.tag}
      isAdmin={isAdmin}
      counts={placeCounts}
      tags={tags}
      compact={!twoColumn}
      hrefFor={(target: Place) => searchHref(placeSearch(target))}
      tagHref={(tag) => searchHref({ tag })}
      onPlace={(target: Place) => onSearch(goToPlace(search, target))}
      onTag={(tag) => onSearch(goToTag(search, tag))}
    />
  )

  const statusTabs = [
    { value: 'all', label: 'All', count: statusCounts && statusCounts.final + statusCounts.draft },
    { value: 'final', label: STATUS_LABELS.final, count: statusCounts?.final },
    { value: 'draft', label: STATUS_LABELS.draft, count: statusCounts?.draft },
  ]

  return (
    <TooltipProvider>
      <div
        ref={rootRef}
        className="index-page tw:@container/section-nav"
        style={{ fontFamily: T.font, minWidth: 0 }}
      >
        <div
          className="tw:grid tw:items-start"
          style={{
            gridTemplateColumns: twoColumn ? `${NAV_WIDTH}px minmax(0, 1fr)` : 'minmax(0, 1fr)',
            columnGap: 32,
            rowGap: 16,
          }}
        >
          {twoColumn ? (
            <aside
              aria-label="Artifacts sections"
              className="tw:sticky tw:top-0 tw:overflow-y-auto"
              style={{
                height: '100vh',
                marginLeft: 'calc(-1 * var(--space-4))',
                marginTop: 'calc(-1 * var(--space-4))',
                padding: 'var(--space-4) var(--space-2)',
                borderRight: `1px solid ${T.border}`,
              }}
            >
              {nav}
            </aside>
          ) : (
            <div className="tw:@container/section-nav" style={{ maxWidth: 600, width: '100%' }}>
              {nav}
            </div>
          )}
          <div className="tw:min-w-0" style={{ maxWidth: 'var(--width-wide)' }}>
            <div
              className="tw:mb-4 tw:flex tw:items-center tw:justify-between tw:gap-2 tw:text-xs"
              style={{ color: T.textMuted }}
            >
              <span>
                {narrow ? 'Design B' : 'New Artifacts page, design B'} ·{' '}
                <a href={currentPageLink(search)} style={{ color: T.link }}>
                  {narrow ? 'Current page' : 'Back to the current page'}
                </a>
              </span>
              <FeedbackButton
                initial={state.data?.my_feedback}
                onSend={(body) => feedback.mutateAsync(body)}
              />
            </div>
            <div className="tw:mb-6 tw:flex tw:items-start tw:justify-between tw:gap-3">
              <div className="tw:min-w-0">
                <h1 className="page-title tw:flex tw:items-baseline tw:gap-2">
                  {placeTitle}
                  {(isDesignSystems ? designSystems.isSuccess : settled && !failed) && (
                    <span
                      className="tw:text-base tw:font-medium tw:tabular-nums"
                      style={{ color: T.textMuted }}
                    >
                      {isDesignSystems
                        ? search.q
                          ? `${designSystemRows.length} of ${allDesignSystems.length}`
                          : allDesignSystems.length
                        : headingCount}
                    </span>
                  )}
                </h1>
                <p className="page-lede">{placeLede}</p>
              </div>
              {isDesignSystems
                ? narrow && (
                    <Button
                      type="button"
                      variant="primary"
                      size="small"
                      onClick={openNewDesignSystem}
                    >
                      New design system
                    </Button>
                  )
                : (narrow || nothingAtAll) && (
                    <NewMenu
                      onDesignSystem={() => {
                        onSearch(placeSearch('design-systems'))
                        openNewDesignSystem()
                      }}
                    />
                  )}
            </div>
            {isDesignSystems && (
              <>
                <div className="fbar fbar--ranked" role="group" aria-label="Find design systems">
                  <div className="fbar__search" role="search">
                    <SearchInput
                      ref={searchRef}
                      className="fbar__search-input"
                      role="searchbox"
                      aria-label="Search design systems"
                      placeholder="Search design systems"
                      aria-keyshortcuts="/"
                      autoComplete="off"
                      value={draft}
                      disableDebounce
                      allowClear
                      onValueChange={setDraft}
                    />
                  </div>
                  <span className="fbar__end tw:flex tw:items-center tw:gap-2">
                    {isAdmin && missingExamples > 0 && (
                      <Button
                        type="button"
                        variant="outline"
                        size="small"
                        disabled={importExamples.isPending}
                        onClick={() => importExamples.mutate()}
                      >
                        Add {plural(missingExamples, 'starter design system')}
                      </Button>
                    )}
                    {!narrow && (
                      <Button
                        type="button"
                        variant="primary"
                        size="small"
                        onClick={openNewDesignSystem}
                      >
                        New design system
                      </Button>
                    )}
                  </span>
                </div>
                <DesignSystemsList
                  rows={designSystemRows}
                  state={
                    designSystems.isError ? 'failed' : designSystems.isPending ? 'loading' : 'ready'
                  }
                  narrow={narrow}
                  searching={Boolean(search.q)}
                  onNew={openNewDesignSystem}
                  onClearSearch={() => onSearch(placeSearch('design-systems'))}
                />
              </>
            )}
            {!isDesignSystems && !nothingAtAll && (
              <>
                <div className="fbar fbar--ranked" role="group" aria-label="Find artifacts">
                  <div className="fbar__search" role="search">
                    <SearchInput
                      ref={searchRef}
                      className="fbar__search-input"
                      role="searchbox"
                      aria-label="Search artifacts"
                      placeholder={narrow ? 'Search' : 'Search titles and text'}
                      aria-keyshortcuts="/"
                      autoComplete="off"
                      value={draft}
                      disableDebounce
                      allowClear
                      onValueChange={setDraft}
                    />
                  </div>
                  <FacetFilter
                    label="Filter artifacts"
                    facets={facets}
                    rows={statusRows}
                    selection={selection}
                    onChange={setSelection}
                    menu={menu}
                    counts
                  />
                  <FacetToggle
                    label="Live data"
                    icon={<Activity aria-hidden />}
                    pressed={Boolean(search.live)}
                    count={liveCount}
                    onChange={(pressed) => patch({ live: pressed || undefined })}
                  />
                  <span className="fbar__end tw:flex tw:items-center tw:gap-2">
                    <SortMenu search={search} onPatch={patch} />
                    {!narrow && (
                      <NewMenu
                        onDesignSystem={() => {
                          onSearch(placeSearch('design-systems'))
                          openNewDesignSystem()
                        }}
                      />
                    )}
                  </span>
                </div>
                <FacetChips
                  facets={facets}
                  selection={selection}
                  onChange={setSelection}
                  onEdit={menu.openAt}
                />
                {place !== 'trash' && (
                  <FilterTabs
                    label="Status"
                    tabs={statusTabs}
                    value={search.status ?? 'all'}
                    onChange={(next) =>
                      patch({ status: next === 'all' ? undefined : (next as 'final' | 'draft') })
                    }
                  />
                )}
              </>
            )}
            {needsChannel && (
              <p className="tw:mb-3 tw:text-sm">
                To watch an artifact, first choose where notifications go on your{' '}
                <a href={WATCHES_PATH} style={{ color: T.link }}>
                  watches page
                </a>
                .
              </p>
            )}
            {!isDesignSystems && <div>{body()}</div>}
            <NewDesignSystemPanel
              key={newDesignSystemOpen ? 'open' : 'closed'}
              open={newDesignSystemOpen}
              onOpenChange={setNewDesignSystemOpen}
              submitting={createDesignSystem.isPending}
              error={newDesignSystemError}
              onCreate={(body) => createDesignSystem.mutate(body)}
            />
          </div>
        </div>
        <Toaster />
      </div>
    </TooltipProvider>
  )
}
