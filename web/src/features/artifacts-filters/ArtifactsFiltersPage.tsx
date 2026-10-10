import { Button, ButtonInline, Toaster, TooltipProvider, toast } from '@keboola/design'
import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { ArrowUpRight, Bell } from '@keboola/design/icons'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import {
  FacetChips,
  FacetFilter,
  IndexBody,
  SidePanel,
  StateView,
  useFacetMenu,
} from '../../patterns'
import { appliedCount, applyFacets, type FacetSelection } from '../../patterns/facets'
import { plural } from './format'
import { T } from './styles'
import type { ArtifactPatch, ArtifactRowData, FacetQuery } from './types'
import { KEYS, WATCHES_PATH, artifactsFiltersApi, isNoDefaultChannel, type FiltersApi } from './api'
import { ArtifactDrawer } from './ArtifactDrawer'
import {
  ArtifactCard,
  columns,
  ownerName,
  type DetailsFocus,
  type FocusRequest,
  type RowContext,
} from './columns'
import {
  DesignSystemDetails,
  DesignSystemsList,
  designSystemKey,
  NewDesignSystemPanel,
  matchesDesignSystem,
  type DesignSystemRow,
} from './DesignSystems'
import {
  DEFAULT_DISPLAY,
  DisplayMenu,
  GROUP_LABELS,
  groupRows,
  isDefaultDisplay,
  useLayout,
  shows,
  useDisplay,
  type DisplayPrefs,
} from './Display'
import { ArtifactExamples, ArtifactExamplesButton, useArtifactsGuide } from './ArtifactExamples'
import { ArtifactPreview } from './ArtifactPreview'
import {
  AddContentSystemPanel,
  ContentSystemDetails,
  ContentSystemsList,
  contentSystemKey,
  matchesContentSystem,
  SystemsExplainerButton,
  type ContentSystemRow,
} from './ContentSystems'
import { LoadMoreOnScroll } from './LoadMoreOnScroll'
import { NewArtifactButton, NewArtifactContext, NewReportButton } from './Menus'
import { SearchBox } from './SearchBox'
import { NewArtifactDialog } from './NewArtifactDialog'
import { WatchChannelDialog } from './WatchChannelDialog'
import { watchChannelApi } from './watchChannelApi'
import type { TagCount } from './TagsField'
import {
  ViewBar,
  ViewTabs,
  hasViewChanges,
  sameDisplay,
  sameSearch,
  viewSearch,
  useSavedViews,
  type SavedView,
} from './Views'
import { rowFacets } from './rowFacets'
import { TagPicker } from './TagsField'
import {
  PLACE_DESCRIPTIONS,
  PLACE_TITLES,
  SORT_LABELS,
  clearFilters,
  tagsOf,
  isFiltered,
  isSentToMe,
  listQuery,
  ownerIdsToNames,
  placeOf,
  placeSearch,
  searchHref,
  selectionOf,
  defaultSort,
  sortOf,
  withSelection,
  type FiltersSearch,
  type Place,
} from './state'

const NARROW_QUERY = '(max-width: 760px)'
const COMPACT_TABLE_MAX = 1100
const DOCK_MIN = 1100
const DRAWER_WIDTH = 400
const SHARING_QUERIES = new Set(['shares', 'share-groups', 'people'])
const AUTO_PAGES = 4
const RENDER_STEP = 50
const EXAMPLES_NOTES: Partial<Record<Place, string>> = {
  mine: 'You have not published any artifacts yet.',
}

type BulkAction = 'final' | 'draft' | 'watch' | 'tag' | 'trash' | 'restore'

export function bulkEligible(action: BulkAction, row: ArtifactRowData): boolean {
  const trashed = row.status === 'trashed'
  const canEdit = row.capabilities?.edit === true
  if (action === 'watch') return !row.i_watch && !trashed
  if (action === 'tag') return !trashed
  if (action === 'restore') return canEdit && trashed
  if (action === 'final' || action === 'draft') return canEdit && !trashed && row.status !== action
  return canEdit && !trashed
}

function readableError(error: unknown): string {
  const message = error instanceof Error ? error.message : ''
  if (message.startsWith('{')) {
    try {
      const parsed = JSON.parse(message) as { message?: unknown }
      if (typeof parsed.message === 'string') return parsed.message
    } catch {
      return 'Something went wrong'
    }
  }
  return message || 'Something went wrong'
}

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

function useFacets(api: FiltersApi, query: FacetQuery) {
  return useQuery({
    queryKey: KEYS.facets(query),
    queryFn: () => api.facets(query),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  })
}

export interface ArtifactsFiltersPageProps {
  client: ApiClient
  search: FiltersSearch
  currentUserId: string | null
  isAdmin: boolean
  instanceName: string
  instanceSettings?: ArtifactSettings
  newArtifactRequest?: number
  onSearch: (next: FiltersSearch, options?: { replace?: boolean }) => void
}

export interface ArtifactSettings {
  public_links: boolean
  default_visibility: 'instance' | 'public'
  host: string | null
}

export function ArtifactsFiltersPage({
  client,
  search,
  currentUserId: me,
  isAdmin,
  instanceName,
  instanceSettings,
  newArtifactRequest = 0,
  onSearch,
}: ArtifactsFiltersPageProps) {
  const api = useMemo(() => artifactsFiltersApi(client), [client])
  const watchApi = useMemo(() => watchChannelApi(client), [client])
  const queryClient = useQueryClient()
  const narrow = useNarrow()
  const rootRef = useRef<HTMLDivElement | null>(null)
  const width = useWidth(rootRef)
  const compactTable = width !== null && width < COMPACT_TABLE_MAX
  const docked = (width === null || width >= DOCK_MIN) && Boolean(search.sel)
  const searchRef = useRef<HTMLInputElement | null>(null)
  const place = placeOf(search)
  const selectedTags = tagsOf(search)
  const [baseDisplay, setBaseDisplay] = useDisplay(place)
  const [layout, setLayout] = useLayout()
  const savedViews = useSavedViews(me)
  const activeView = search.v ? savedViews.views.find((v) => v.id === search.v) : undefined
  const unknownView = Boolean(search.v) && !activeView
  const [drafts, setDrafts] = useState<
    Record<string, { search?: FiltersSearch; display?: DisplayPrefs }>
  >({})
  const display = activeView ? (drafts[activeView.id]?.display ?? activeView.display) : baseDisplay
  const setDisplay = (next: DisplayPrefs) =>
    activeView
      ? setDrafts((d) => ({ ...d, [activeView.id]: { ...d[activeView.id], display: next } }))
      : setBaseDisplay(next)
  const clearDraft = (id: string | undefined) =>
    id &&
    setDrafts((d) => {
      if (!(id in d)) return d
      const next = { ...d }
      delete next[id]
      return next
    })
  const viewChanged = activeView
    ? !sameSearch(search, activeView.search) || !sameDisplay(display, activeView.display)
    : hasViewChanges(search) || !isDefaultDisplay(display)
  const changedIds = new Set([
    ...Object.keys(drafts).filter((id) => id !== activeView?.id),
    ...(activeView && viewChanged ? [activeView.id] : []),
  ])
  const leaveView = () => {
    if (activeView && viewChanged)
      setDrafts((d) => ({
        ...d,
        [activeView.id]: { search: viewSearch(search), display },
      }))
  }
  const [editor, setEditor] = useState<
    { mode: 'create' } | { mode: 'edit'; view: SavedView } | null
  >(null)
  const placeTitle = activeView?.name ?? PLACE_TITLES[place]
  const placeLede = activeView
    ? (activeView.description ?? `A view you saved, starting from ${PLACE_TITLES[place]}.`)
    : PLACE_DESCRIPTIONS[place]
  const sharedPlace = place === 'shared'
  const patch = (next: Partial<FiltersSearch>, options?: { replace?: boolean }) =>
    onSearch({ ...search, ...(unknownView ? { v: undefined } : {}), ...next }, options)

  const commitSearch = (next: string) =>
    patch(
      next
        ? { q: next }
        : { q: undefined, sort: search.sort === 'relevance' ? undefined : search.sort },
      { replace: true },
    )

  const menu = useFacetMenu()
  const openMenu = useRef(menu.setOpen)
  openMenu.current = menu.setOpen
  const drawerRef = useRef<HTMLElement | null>(null)
  const lastOpened = useRef<string | null>(null)
  const closeDrawer = useRef<(() => void) | null>(null)
  closeDrawer.current = search.sel ? () => patch({ sel: undefined }) : null
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      const typing =
        target?.isContentEditable ||
        ['INPUT', 'TEXTAREA', 'SELECT'].includes(target?.tagName ?? '') ||
        target?.closest('[role="menu"], [role="dialog"], [role="listbox"]') !== null
      if (typing || event.metaKey || event.ctrlKey || event.altKey) return
      if (event.key === 'Escape' && closeDrawer.current) {
        event.preventDefault()
        closeDrawer.current()
        return
      }
      if (event.key === '/' && searchRef.current) {
        event.preventDefault()
        searchRef.current.focus()
      }
      if ((event.key === 'f' || event.key === 'F') && document.querySelector('.fbar-filter')) {
        event.preventDefault()
        openMenu.current(true)
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [])

  const allPlace = useFacets(api, { view: 'all', include_trashed: false })
  const tags: TagCount[] = allPlace.data?.my_labels ?? []

  const query = listQuery(search)
  const isDesignSystems = place === 'design-systems'
  const isContentSystems = place === 'content-systems'
  const isLibrary = isDesignSystems || isContentSystems
  const list = useInfiniteQuery({
    queryKey: KEYS.list(query),
    queryFn: ({ pageParam }) => api.list({ ...query, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => {
      const count = pages.reduce((n, page) => n + page.data.length, 0)
      return last.data.length > 0 && count < last.total ? count : undefined
    },
    placeholderData: keepPreviousData,
    refetchOnWindowFocus: false,
    enabled: !isLibrary,
  })
  const designSystems = useQuery({
    queryKey: KEYS.designSystems,
    queryFn: api.designSystems,
    staleTime: 30_000,
  })
  const contentSystems = useQuery({
    queryKey: KEYS.contentSystems,
    queryFn: api.contentSystems,
    enabled: isContentSystems,
    staleTime: 5 * 60_000,
  })
  const allContentSystems: ContentSystemRow[] =
    (contentSystems.data as { content_systems?: ContentSystemRow[] } | undefined)
      ?.content_systems ?? []
  const contentSystemRows = allContentSystems.filter((row) => matchesContentSystem(row, search.q))
  const selectedContentSystem = isContentSystems
    ? allContentSystems.find((row) => contentSystemKey(row) === search.sel)
    : undefined
  const allDesignSystems: DesignSystemRow[] = designSystems.data?.data ?? []
  const designSystemRows = allDesignSystems.filter((row) => matchesDesignSystem(row, search.q))
  const selectedDesignSystem = isDesignSystems
    ? allDesignSystems.find((row) => designSystemKey(row) === search.sel)
    : undefined
  const selectedLibraryRow = selectedContentSystem ?? selectedDesignSystem
  const linkedSelection = useRef(search.sel)
  const libraryLoaded = isDesignSystems ? designSystems.isSuccess : contentSystems.isSuccess
  const hasLibrarySelection = Boolean(selectedLibraryRow)
  useEffect(() => {
    if (!isLibrary || !libraryLoaded) return
    if (!hasLibrarySelection || !search.sel) {
      linkedSelection.current = undefined
      return
    }
    const key = search.sel
    const timer = window.setTimeout(() => {
      const card = document
        .querySelector<HTMLElement>(`[data-row-title="${CSS.escape(key)}"]`)
        ?.closest<HTMLElement>('.index-card')
      if (!card) return
      const arrived = linkedSelection.current === key
      linkedSelection.current = undefined
      const box = card.getBoundingClientRect()
      if (arrived) card.scrollIntoView({ block: 'center' })
      else if (box.top < 0 || box.bottom > window.innerHeight)
        card.scrollIntoView({ block: 'nearest' })
    }, 0)
    return () => window.clearTimeout(timer)
  }, [isLibrary, libraryLoaded, hasLibrarySelection, search.sel])
  const examples = useQuery({
    queryKey: KEYS.designSystemExamples,
    queryFn: api.designSystemExamples,
    enabled: isAdmin && isDesignSystems,
    staleTime: Infinity,
    retry: false,
  })
  const installed = new Set(allDesignSystems.map((row) => row.slug))
  const missingExamples = (examples.data?.data ?? []).filter((e) => !installed.has(e.slug)).length
  const offerStarters = isAdmin && (examples.isError || missingExamples > 0)
  const [newDesignSystemOpen, setNewDesignSystemOpen] = useState(false)
  const [newDesignSystemError, setNewDesignSystemError] = useState<string | null>(null)
  const loaded = useMemo(() => {
    const seen = new Set<string>()
    return (list.data?.pages.flatMap((page) => page.data) ?? []).filter((row) =>
      seen.has(row.id) ? false : (seen.add(row.id), true),
    )
  }, [list.data])
  const listTotal = list.data?.pages[0]?.total
  const ownerNamed = ownerIdsToNames(search.owner, loaded, (row) => ownerName(row, me))
  const renameOwner = useRef(patch)
  renameOwner.current = patch
  useEffect(() => {
    if (ownerNamed) renameOwner.current({ owner: ownerNamed }, { replace: true })
  }, [ownerNamed])
  const baseRows = sharedPlace ? loaded.filter(isSentToMe) : loaded
  const truncated = list.hasNextPage
  const facets = rowFacets(me, place, {
    match: search.tagmatch ?? 'all',
    onMatchChange: (match) =>
      patch({ tagmatch: match === 'any' ? 'any' : undefined }, { replace: true }),
    topicMatch: search.topicmatch ?? 'any',
    onTopicMatchChange: (match) =>
      patch({ topicmatch: match === 'all' ? 'all' : undefined }, { replace: true }),
  })
  const selection = selectionOf(search)
  const rows = applyFacets(baseRows, facets, selection)
  const total = rows.length
  const loading = list.isPending
  const settled = !loading && !list.isPlaceholderData
  const failed = list.isError && !list.isFetchNextPageError
  const listError = list.error
  const invalidFilters =
    listError instanceof ApiError && (listError.status === 400 || listError.status === 422)
  const filtered = isFiltered(search)
  const nothingAtAll = settled && !failed && baseRows.length === 0 && !filtered && place === 'all'
  const examplesPlace = place === 'all' || place === 'mine'
  const showExamples = examplesPlace && !filtered && !activeView && settled && !failed
  const guide = useArtifactsGuide(api, !isLibrary)

  const serverNarrowed =
    listQuery(search).tag !== undefined || listQuery(search).keyword !== undefined
  const placeTotal = sharedPlace || serverNarrowed || list.isPlaceholderData ? undefined : listTotal
  const ofTotal = placeTotal ?? (truncated ? undefined : sharedPlace ? baseRows.length : total)
  const headingCount =
    filtered && truncated
      ? `${total}+`
      : filtered && ofTotal !== undefined && ofTotal !== total
        ? `${total} of ${ofTotal}`
        : truncated && ofTotal === undefined
          ? `${total}+`
          : (ofTotal ?? total)

  const setSelection = (next: FacetSelection) => {
    const before = search
    const cleared = appliedCount(next) === 0 && appliedCount(selectionOf(search)) > 0
    onSearch(withSelection(search, next))
    if (!cleared) return
    window.setTimeout(() => {
      document.querySelector<HTMLElement>('.fbar-filter .tb-btn')?.focus()
    }, 0)
    if (editor) return
    toast.success('Cleared all filters', {
      id: 'filters-cleared',
      action: { label: 'Undo', onClick: () => onSearch(before) },
    })
  }

  const relaxCandidates: { label: string; next: FiltersSearch; total: number }[] = [
    ...facets
      .filter((f) => (selection[f.key]?.length ?? 0) > 0)
      .filter((f) => f.key !== 'tags' || listQuery(search).tag === undefined)
      .filter((f) => f.key !== 'topic' || listQuery(search).keyword === undefined)
      .map((f) => {
        const rest = { ...selection }
        delete rest[f.key]
        return {
          label: `“${f.label}: ${(selection[f.key] ?? []).join(', ')}”`,
          next: withSelection(search, rest),
          total: applyFacets(baseRows, facets, rest).length,
        }
      }),
  ]
  const bestRelax = relaxCandidates.filter((c) => c.total > 0).sort((a, b) => b.total - a.total)[0]

  const createDesignSystem = useMutation({
    mutationFn: api.createDesignSystem,
    onSuccess: (created) => {
      setNewDesignSystemOpen(false)
      setNewDesignSystemError(null)
      toast.success(`Created ${created.name ?? created.slug}`)
      onSearch({ view: 'design-systems', sel: created.slug ?? undefined })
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
  const [addContentSystemOpen, setAddContentSystemOpen] = useState(false)
  const importWorkedExamples = useMutation({
    mutationFn: api.importContentSystemExamples,
    onSuccess: (result) => {
      const parts = [
        result.imported.length > 0 && `added ${plural(result.imported.length, 'example')}`,
        (result.updated?.length ?? 0) > 0 && `updated ${result.updated?.length}`,
        (result.conflicts?.length ?? 0) > 0 &&
          `left ${result.conflicts?.length} alone because they were changed`,
      ].filter(Boolean)
      toast.success(
        parts.length > 0
          ? `Worked examples: ${parts.join(', ')}`
          : 'Every worked example is already current',
      )
      return queryClient.invalidateQueries({ queryKey: KEYS.all })
    },
    onError: (error) => toast.error(readableError(error)),
  })
  const [newArtifactOpen, setNewArtifactOpen] = useState(false)
  const [newArtifactPreset, setNewArtifactPreset] = useState<
    { contentSystem?: string; writingStyle?: string; designSystem?: string } | undefined
  >(undefined)
  const openNewArtifactWith = (preset: {
    contentSystem?: string
    writingStyle?: string
    designSystem?: string
  }) => {
    setNewArtifactPreset(preset)
    newArtifactOpener.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null
    setNewArtifactOpen(true)
  }
  const useContentSystem = (row: ContentSystemRow) =>
    openNewArtifactWith(
      row.content_kind === 'style' ? { writingStyle: row.ref } : { contentSystem: row.ref },
    )

  useEffect(() => {
    if (newArtifactRequest > 0) setNewArtifactOpen(true)
  }, [newArtifactRequest])
  const newArtifactOpener = useRef<HTMLElement | null>(null)
  const openNewArtifactDialog = () => {
    newArtifactOpener.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null
    setNewArtifactOpen(true)
  }
  const [needsChannel, setNeedsChannel] = useState(false)
  const [watchTarget, setWatchTarget] = useState<{ id: string; title: string } | null>(null)
  const [watchDialogOpen, setWatchDialogOpen] = useState(false)
  const [pendingWatches, setPendingWatches] = useState<ArtifactRowData[]>([])
  const refresh = () => queryClient.invalidateQueries({ queryKey: KEYS.all })
  const refreshAfterSharing = () =>
    queryClient.invalidateQueries({
      queryKey: KEYS.all,
      predicate: (query) => !SHARING_QUERIES.has(String(query.queryKey[1])),
    })
  const fail = (error: unknown) => {
    if (isNoDefaultChannel(error)) setNeedsChannel(true)
    else toast.error(readableError(error))
  }
  const watch = useMutation({
    mutationFn: (row: ArtifactRowData) =>
      row.i_watch ? api.unwatch(row.id) : api.watch(row.id).then(() => undefined),
    onError: (error, row) => {
      if (
        error instanceof ApiError &&
        error.status === 409 &&
        error.message.includes('watch_exists')
      ) {
        toast.info(readableError(error))
        return refresh()
      }
      if (isNoDefaultChannel(error) && !row.i_watch) {
        setPendingWatches([])
        setWatchTarget({ id: row.id, title: row.title || 'Untitled artifact' })
        setWatchDialogOpen(true)
        return
      }
      return fail(error)
    },
    onSuccess: (_d, row) => {
      setNeedsChannel(false)
      if (row.i_watch)
        toast.success('Stopped watching', {
          id: `unwatch-${row.id}`,
          action: { label: 'Watch again', onClick: () => watch.mutate({ ...row, i_watch: false }) },
        })
      else
        toast.success('Watching', {
          id: `watch-${row.id}`,
          description: (
            <span>
              New versions and comments go to your default notification channel.{' '}
              <a href={WATCHES_PATH} style={{ color: 'inherit', textDecoration: 'underline' }}>
                Change
              </a>
            </span>
          ),
          action: { label: 'Undo', onClick: () => watch.mutate({ ...row, i_watch: true }) },
        })
      return refresh()
    },
  })
  const settings = useMutation({
    mutationFn: ({ row, body }: { row: ArtifactRowData; body: ArtifactPatch }) =>
      api.patch(row.id, body),
    onSuccess: () => refresh(),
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
    onSuccess: (_d, row) => {
      toast.success('Restored as a draft')
      if (place === 'trash' && search.sel === row.id) patch({ sel: undefined })
      return refresh()
    },
    onError: fail,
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

  const [checked, setChecked] = useState<ReadonlySet<string>>(new Set())
  const scopeKey = JSON.stringify([listQuery(search), selectionOf(search), search.status])
  useEffect(() => {
    setChecked(new Set())
  }, [scopeKey])
  const [reveal, setReveal] = useState({ key: scopeKey, count: RENDER_STEP })
  const shownCount = reveal.key === scopeKey ? reveal.count : RENDER_STEP
  const [focusRequest, setFocusRequest] = useState<FocusRequest | undefined>()
  const focusSeq = useRef(0)
  const selectedFromList =
    search.sel && !isLibrary ? loaded.find((r) => r.id === search.sel) : undefined
  const one = useQuery({
    queryKey: KEYS.one(search.sel ?? ''),
    queryFn: () => api.one(search.sel ?? ''),
    enabled: Boolean(search.sel) && !isLibrary && !selectedFromList && !list.isPending,
  })
  const selectedRow = selectedFromList ?? one.data ?? null
  const versions = useQuery({
    queryKey: KEYS.versions(search.sel ?? ''),
    queryFn: () => api.versions(search.sel ?? ''),
    enabled: Boolean(selectedRow),
    staleTime: 30_000,
  })
  const showDetails = (row: ArtifactRowData, focus?: DetailsFocus) => {
    if (focus) {
      focusSeq.current += 1
      setFocusRequest({ focus, seq: focusSeq.current, id: row.id })
    }
    patch({ sel: row.id })
  }
  const focusDrawerOnOpen = useRef(false)
  focusDrawerOnOpen.current = docked && focusRequest?.focus !== 'tags'
  useEffect(() => {
    if (search.sel) {
      lastOpened.current = search.sel
      if (focusDrawerOnOpen.current) drawerRef.current?.focus({ preventScroll: true })
      return
    }
    const id = lastOpened.current
    lastOpened.current = null
    if (!id) return
    const active = document.activeElement
    if (active && active !== document.body && !drawerRef.current?.contains(active)) return
    const target =
      document.querySelector<HTMLElement>(`[data-row-title="${CSS.escape(id)}"]`) ??
      searchRef.current
    target?.focus({ preventScroll: true })
  }, [search.sel])
  const detailsHref = (row: ArtifactRowData) => searchHref({ ...search, sel: row.id })
  const settingsHref = (row: ArtifactRowData) =>
    `/artifacts/${encodeURIComponent(row.id)}?return=${encodeURIComponent(
      searchHref({ ...search, sel: row.id }),
    )}`
  const rename = useMutation({
    mutationFn: ({ row, title }: { row: ArtifactRowData; title: string }) =>
      api.rename(row.id, title),
    onSuccess: () => {
      toast.success('Renamed')
      return refresh()
    },
    onError: fail,
  })
  const editTags = useMutation({
    scope: { id: 'artifact-tags' },
    mutationFn: ({
      row,
      add,
      remove,
    }: {
      row: ArtifactRowData
      add?: string[]
      remove?: string[]
    }) => api.setTags(row.id, { add, remove }),
    onSuccess: (_d, { row, remove }) => {
      const removed = remove?.[0]
      if (removed)
        toast.success(`Removed tag “${removed}”`, {
          id: `tags-${row.id}`,
          action: {
            label: 'Undo',
            onClick: () => editTags.mutate({ row, add: [removed] }),
          },
        })
      return refresh()
    },
    onError: fail,
  })
  const bulk = useMutation({
    mutationFn: async ({
      action,
      targets,
      tag,
    }: {
      action: BulkAction
      targets: ArtifactRowData[]
      tag?: string
    }) => {
      const eligible = targets.filter((row) => bulkEligible(action, row))
      const run = (row: ArtifactRowData): Promise<unknown> => {
        if (action === 'final' || action === 'draft') return api.patch(row.id, { status: action })
        if (action === 'watch') return api.watch(row.id)
        if (action === 'tag') return api.setTags(row.id, { add: [tag ?? ''] })
        if (action === 'restore') return api.restore(row.id)
        return api.trash(row.id)
      }
      const results = await Promise.allSettled(eligible.map(run))
      const done = eligible.filter((_row, i) => results[i]?.status === 'fulfilled')
      const noChannel = eligible.filter((_row, i) => {
        const result = results[i]
        return result?.status === 'rejected' && isNoDefaultChannel(result.reason)
      })
      return {
        done,
        noChannel,
        skipped: targets.length - eligible.length,
        failed: eligible.length - done.length - noChannel.length,
      }
    },
    onSuccess: ({ done, noChannel, skipped, failed }, { action, tag }) => {
      const [first, ...rest] = noChannel
      if (first) {
        setPendingWatches(rest)
        setWatchTarget({ id: first.id, title: first.title || 'Untitled artifact' })
        setWatchDialogOpen(true)
        if (done.length === 0 && failed === 0) return refresh()
      }
      const what = {
        final: 'Marked as final',
        draft: 'Reopened as draft',
        watch: 'Watching',
        tag: `Tagged “${tag ?? ''}”`,
        trash: 'Moved to trash',
        restore: done.length === 1 ? 'Restored as a draft' : 'Restored as drafts',
      }[action]
      const notes = [
        skipped > 0
          ? `${plural(skipped, 'artifact')} left as ${skipped === 1 ? 'it was' : 'they were'}: already done, or you cannot change ${skipped === 1 ? 'it' : 'them'}`
          : '',
        failed > 0 ? `${plural(failed, 'artifact')} failed` : '',
      ].filter(Boolean)
      if (action === 'trash' && done.length > 0)
        notes.push('Restoring them later makes them drafts again')
      toast.success(`${what}: ${plural(done.length, 'artifact')}`, {
        description: notes.join('. ') || undefined,
        action:
          action === 'trash' && done.length > 0
            ? {
                label: 'Undo',
                onClick: () => {
                  Promise.allSettled(done.map((row) => api.restore(row.id)))
                    .then((results) => {
                      const back = results.filter((r) => r.status === 'fulfilled').length
                      const lost = results.length - back
                      if (back > 0)
                        toast.success(
                          `${back === 1 ? 'Restored as a draft' : 'Restored as drafts'}: ${plural(back, 'artifact')}`,
                          {
                            description:
                              lost > 0
                                ? `${plural(lost, 'artifact')} could not be restored`
                                : undefined,
                          },
                        )
                      else toast.error('Nothing could be restored. Try again from the trash.')
                    })
                    .then(refresh)
                },
              }
            : undefined,
      })
      const doneIds = new Set(done.map((row) => row.id))
      const leaves = action === 'restore' || (action === 'trash' && place !== 'trash')
      if (leaves && search.sel && doneIds.has(search.sel)) patch({ sel: undefined })
      if (done.length > 0)
        setChecked((prev) => new Set([...prev].filter((id) => !doneIds.has(id) && failed > 0)))
      return refresh()
    },
    onError: fail,
  })
  const checkedRows = rows.filter((row) => checked.has(row.id))
  const visibleKey = rows.map((row) => row.id).join('|')
  useEffect(() => {
    const visible = new Set(visibleKey.split('|'))
    setChecked((prev) => {
      const next = [...prev].filter((id) => visible.has(id))
      return next.length === prev.size ? prev : new Set(next)
    })
  }, [visibleKey])
  const canBulk = (action: BulkAction) => checkedRows.some((row) => bulkEligible(action, row))
  const anyEditable = checkedRows.some((row) => row.capabilities?.edit === true)
  const runBulk = (action: BulkAction, tag?: string) => {
    if (!bulk.isPending && checkedRows.length > 0)
      bulk.mutate({ action, targets: checkedRows, tag })
  }

  const ctx: RowContext = {
    me,
    activeTags: selectedTags,
    show: (property) => shows(display, property),
    selectedId: search.sel,
    checked,
    onCheck: (row, on) =>
      setChecked((prev) => {
        const next = new Set(prev)
        if (on) next.add(row.id)
        else next.delete(row.id)
        return next
      }),
    onShowDetails: showDetails,
    detailsHref,
    settingsHref,
    watchPendingId: watch.isPending ? (watch.variables?.id ?? null) : null,
    onWatch: (row) => {
      if (!watch.isPending) watch.mutate(row)
    },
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
    if (activeView && !search.q && sameSearch(search, activeView.search))
      return {
        message: `Nothing in “${activeView.name}” right now. Its filters match no artifacts you can open.`,
      }
    if (filtered) {
      const searchOnly = Boolean(search.q) && appliedCount(selection) === 0
      const what = search.q ? `Nothing matches “${search.q}”` : 'No artifacts match these filters'
      const where = truncated
        ? `among the first ${loaded.length} in ${placeTitle}`
        : `in ${placeTitle}`
      return {
        message: bestRelax
          ? `${what} ${where}. Removing ${bestRelax.label} would show ${plural(bestRelax.total, 'artifact')}.`
          : `${what} ${where}.${truncated ? (autoLoad ? ' Looking through the rest…' : ' Load more to look further.') : ''}`,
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
            {search.q && (
              <Button
                type="button"
                variant="outline"
                size="small"
                onClick={() => onSearch({ ...search, q: undefined, sort: undefined })}
              >
                Clear search
              </Button>
            )}
            {!searchOnly && (
              <Button
                type="button"
                variant="outline"
                size="small"
                onClick={() => onSearch(clearFilters(search))}
              >
                Clear all filters
              </Button>
            )}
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
          'You are not watching anything yet. Select the eye on an artifact to hear about its new versions and comments.',
      }
    if (place === 'shared')
      return {
        message: truncated
          ? `None of the first ${loaded.length} artifacts shared with you were sent to you or your groups. Looking through the rest…`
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
          <>
            <NewReportButton />
            <NewArtifactButton />
          </>
        ),
      }
    if (place === 'instance') return { message: 'No artifacts on this instance yet.' }
    return {
      message:
        'No artifacts yet. An artifact is a document or page you or your assistant publish at a stable link, for others to read, comment on and build on.',
      action: (
        <>
          <NewReportButton />
          <NewArtifactButton />
        </>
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

  const autoLoad =
    !list.isFetchNextPageError && (!filtered || (list.data?.pages.length ?? 0) < AUTO_PAGES)
  const loadMore = truncated ? (
    <>
      {list.isFetchNextPageError && (
        <p className="tw:mb-2 tw:text-center tw:text-sm" style={{ color: T.textSecondary }}>
          The next artifacts could not be loaded.
        </p>
      )}
      <LoadMoreOnScroll
        busy={list.isFetchingNextPage}
        auto={autoLoad}
        onLoad={() => void list.fetchNextPage({ cancelRefetch: false })}
      />
    </>
  ) : null
  const drawn = rows.slice(0, shownCount)
  const footer =
    rows.length > drawn.length ? (
      <div className="tw:mt-3">
        <LoadMoreOnScroll
          key={shownCount}
          busy={false}
          onLoad={() => setReveal({ key: scopeKey, count: shownCount + RENDER_STEP })}
        />
      </div>
    ) : truncated ? (
      <div className="tw:mt-3">
        <p className="tw:mb-2 tw:text-sm" style={{ color: T.textMuted }}>
          Loaded {loaded.length} of {listTotal} by {SORT_LABELS[sortOf(search)].toLowerCase()}.
          {filtered
            ? autoLoad
              ? ' Filters look at the loaded artifacts. More load as you scroll.'
              : ' Filters look at the loaded artifacts. Load more to look further.'
            : ''}
        </p>
        {loadMore}
      </div>
    ) : undefined

  const body = () => {
    const ready = failed ? 'failed' : loading ? 'loading' : 'ready'
    if (ready === 'ready' && total === 0 && showExamples && !truncated)
      return (
        <ArtifactExamples
          narrow={narrow}
          guide={guide}
          note={place === 'all' ? undefined : EXAMPLES_NOTES[place]}
          host={instanceSettings?.host}
        />
      )
    if (ready === 'ready' && total === 0) {
      const { message, action } = emptyState()
      return (
        <>
          <StateView
            state={filtered ? 'nothing_found' : 'empty'}
            message={message}
            action={action}
          />
          {loadMore}
        </>
      )
    }
    const visibleIds = drawn.map((row) => row.id)
    const checkedVisible = visibleIds.filter((id) => checked.has(id)).length
    const tableColumns = columns(ctx, compactTable || docked, {
      checked:
        checkedVisible === 0
          ? false
          : checkedVisible === visibleIds.length
            ? true
            : 'indeterminate',
      onChange: (on) => setChecked(on ? new Set(visibleIds) : new Set()),
    }).filter((col) => !(docked && (col.id === 'made_by' || col.id === 'status')))
    return (
      <IndexBody<ArtifactRowData>
        columns={tableColumns}
        rows={drawn}
        rowKey={(r) => r.id}
        state={ready}
        messages={messages}
        view={narrow || layout === 'grid' ? 'cards' : 'table'}
        card={(row) => (
          <ArtifactCard
            row={row}
            ctx={ctx}
            preview={layout === 'grid' ? <ArtifactPreview row={row} api={api} /> : undefined}
          />
        )}
        onRowActivate={(row) => showDetails(row)}
        selectedKey={search.sel}
        footer={footer}
        groups={groupRows(drawn, display.group, me, [...selectedTags, ...tags.map((t) => t.tag)])}
      />
    )
  }

  const placeTabs: Place[] = [
    'all',
    'mine',
    'shared',
    'watching',
    ...(isAdmin ? ['instance' as const] : []),
  ]
  const openView = (view: SavedView) => {
    setEditor(null)
    leaveView()
    onSearch({ ...(drafts[view.id]?.search ?? view.search), v: view.id })
  }
  const viewNote =
    [
      editor?.mode === 'create' ? `Starts from ${PLACE_TITLES[place]}` : null,
      editor?.mode === 'edit' && viewChanged ? 'Includes changes you have not saved yet' : null,
      search.sort && search.sort !== 'relevance' && search.sort !== defaultSort(search)
        ? `Sorted by ${SORT_LABELS[search.sort].toLowerCase()}`
        : null,
      display.group === 'none' ? null : `Grouped by ${GROUP_LABELS[display.group].toLowerCase()}`,
      display.hidden.some((p) => !DEFAULT_DISPLAY.hidden.includes(p))
        ? plural(
            display.hidden.filter((p) => !DEFAULT_DISPLAY.hidden.includes(p)).length,
            'field',
          ) + ' hidden'
        : null,
      search.q ? (editor ? `Search “${search.q}” is not saved` : 'Search is not saved') : null,
    ]
      .filter(Boolean)
      .join(' · ') || null
  const focusActiveTab = () =>
    window.setTimeout(() => {
      document.querySelector<HTMLElement>('nav[aria-label="Views"] [aria-current="page"]')?.focus()
    }, 0)
  const createView = (draft: { name: string; description?: string }) => {
    const { view, stored } = savedViews.create(draft, search, display)
    setEditor(null)
    leaveView()
    onSearch({ ...view.search, v: view.id, q: search.q, sel: search.sel })
    focusActiveTab()
    if (stored)
      toast.success(`Saved the view “${view.name}”`, {
        description: 'It stays in this browser for now.',
      })
    else
      toast.error(`“${view.name}” could not be stored`, {
        description: 'This browser blocks saving, so the view lasts until you reload.',
      })
  }
  const saveActiveView = () => {
    if (!activeView) return
    savedViews.update(activeView.id, { search, display })
    clearDraft(activeView.id)
    onSearch({ ...search, v: activeView.id })
    toast.success(`Updated the view “${activeView.name}”`)
  }
  const resetActiveView = () => {
    if (!activeView) return
    clearDraft(activeView.id)
    onSearch({ ...activeView.search, v: activeView.id, q: search.q, sel: search.sel })
  }
  const viewTabs = (
    <ViewTabs
      places={placeTabs}
      utilities={['design-systems', 'content-systems', 'trash']}
      activePlace={place}
      activeViewId={activeView?.id ?? null}
      views={savedViews.views}
      hrefFor={(target) => searchHref(placeSearch(target))}
      viewHref={(view) => searchHref({ ...view.search, v: view.id })}
      onPlace={(target) => {
        setEditor(null)
        leaveView()
        onSearch(placeSearch(target))
      }}
      onView={openView}
      onNew={
        isLibrary || place === 'trash' || nothingAtAll
          ? undefined
          : () => setEditor({ mode: 'create' })
      }
      changedIds={changedIds}
      compact={docked}
      narrow={narrow}
      onEdit={(view) => setEditor({ mode: 'edit', view })}
    />
  )
  const filterButton = (trigger: 'filter' | 'add' = 'filter') => (
    <FacetFilter
      label="Filter artifacts"
      facets={facets}
      rows={baseRows}
      selection={selection}
      onChange={setSelection}
      menu={menu}
      counts
      trigger={trigger}
    />
  )
  const displayMenu = (compact: boolean) => (
    <DisplayMenu
      prefs={display}
      layout={layout}
      onLayout={setLayout}
      search={search}
      compact={compact}
      onChange={setDisplay}
      onPatch={patch}
    />
  )
  const viewActions =
    !isLibrary && place !== 'trash' && viewChanged && !editor ? (
      <span className="tw:flex tw:shrink-0 tw:items-center tw:gap-1">
        {activeView ? (
          <>
            <Button type="button" variant="invisible" size="small" onClick={resetActiveView}>
              Reset
            </Button>
            <Button
              type="button"
              variant="invisible"
              size="small"
              onClick={() => setEditor({ mode: 'create' })}
            >
              Save as new view
            </Button>
            <Button type="button" variant="outline" size="small" onClick={saveActiveView}>
              Save view
            </Button>
          </>
        ) : (
          <Button
            type="button"
            variant="outline"
            size="small"
            onClick={() => setEditor({ mode: 'create' })}
          >
            Save as view
          </Button>
        )}
      </span>
    ) : null

  const contentSystemOpen = isContentSystems && Boolean(search.sel)
  const designSystemOpen = isDesignSystems && Boolean(search.sel)
  const drawerOpen = Boolean(search.sel)
  const drawerLabel = designSystemOpen
    ? 'Design system'
    : !contentSystemOpen
      ? 'Artifact details'
      : selectedContentSystem?.content_kind === 'style'
        ? 'Writing style'
        : 'Document type'
  const renderDrawer = (inSheet: boolean) =>
    designSystemOpen ? (
      selectedDesignSystem ? (
        <DesignSystemDetails
          key={selectedDesignSystem.id}
          row={selectedDesignSystem}
          inSheet={inSheet}
          onClose={() => patch({ sel: undefined })}
          onUse={(row) => openNewArtifactWith({ designSystem: `${row.id}@${row.head_version}` })}
        />
      ) : designSystems.isPending ? (
        <StateView state="loading" message="Loading details…" />
      ) : (
        <StateView
          state="not_found"
          message="This design system is not in the list you can see."
          action={
            <Button
              type="button"
              variant="outline"
              size="small"
              onClick={() => patch({ sel: undefined })}
            >
              Close
            </Button>
          }
        />
      )
    ) : contentSystemOpen ? (
      selectedContentSystem ? (
        <ContentSystemDetails
          key={selectedContentSystem.ref}
          row={selectedContentSystem}
          known={allContentSystems}
          api={api}
          inSheet={inSheet}
          onClose={() => patch({ sel: undefined })}
          onSelect={(row) => patch({ sel: contentSystemKey(row) })}
          onUse={useContentSystem}
        />
      ) : contentSystems.isPending ? (
        <StateView state="loading" message="Loading details…" />
      ) : (
        <StateView
          state="not_found"
          message="This content system is not in the list you can see."
          action={
            <Button
              type="button"
              variant="outline"
              size="small"
              onClick={() => patch({ sel: undefined })}
            >
              Close
            </Button>
          }
        />
      )
    ) : drawerOpen && selectedRow ? (
      <ArtifactDrawer
        inSheet={inSheet}
        row={selectedRow}
        me={me}
        focusRequest={focusRequest}
        onFocusHandled={() => setFocusRequest(undefined)}
        api={api}
        versions={versions.data?.data}
        tagCounts={tags}
        settingsHref={settingsHref(selectedRow)}
        busy={watch.isPending}
        patching={settings.isPending}
        onPatch={(body) => settings.mutate({ row: selectedRow, body })}
        onClose={() => patch({ sel: undefined })}
        onWatch={() => watch.mutate(selectedRow)}
        onCopyLink={() => copyLink(selectedRow)}
        onRename={(title) => rename.mutate({ row: selectedRow, title })}
        statusPending={
          setStatus.isPending && setStatus.variables?.row.id === selectedRow.id
            ? setStatus.variables.status
            : undefined
        }
        onSetStatus={(status) => {
          if (!setStatus.isPending) setStatus.mutate({ row: selectedRow, status })
        }}
        onSetTags={({ add, remove }) => editTags.mutateAsync({ row: selectedRow, add, remove })}
        onSharingChanged={refreshAfterSharing}
        onTrash={() => trash.mutate(selectedRow)}
        onRestore={() => restore.mutate(selectedRow)}
      />
    ) : drawerOpen && (one.isPending || list.isPending) ? (
      <StateView state="loading" message="Loading details…" />
    ) : drawerOpen ? (
      <StateView
        state="not_found"
        message="This artifact is not in the list you can see."
        action={
          <Button
            type="button"
            variant="outline"
            size="small"
            onClick={() => patch({ sel: undefined })}
          >
            Close
          </Button>
        }
      />
    ) : null

  const bulkBar =
    checkedRows.length > 0 && !isLibrary ? (
      <div
        role="region"
        aria-label="Selected artifacts"
        className="tw:mb-3 tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:rounded-md tw:px-3 tw:py-2"
        style={{ background: T.primaryLight }}
      >
        <span className="tw:text-sm tw:font-semibold" style={{ color: T.text }}>
          {checkedRows.length} selected
        </span>
        <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-1">
          {place !== 'trash' && (
            <>
              {anyEditable && (
                <Button
                  type="button"
                  variant="outline"
                  size="small"
                  disabled={bulk.isPending || !canBulk('final')}
                  onClick={() => runBulk('final')}
                >
                  Mark as final
                </Button>
              )}
              {anyEditable && (
                <Button
                  type="button"
                  variant="outline"
                  size="small"
                  disabled={bulk.isPending || !canBulk('draft')}
                  onClick={() => runBulk('draft')}
                >
                  Reopen as draft
                </Button>
              )}
              <TagPicker
                tagCounts={tags}
                selected={[]}
                closeOnPick
                onToggle={(tag) => runBulk('tag', tag)}
                trigger={
                  <Button type="button" variant="outline" size="small" disabled={bulk.isPending}>
                    Add tag…
                  </Button>
                }
              />
              <Button
                type="button"
                variant="outline"
                size="small"
                disabled={bulk.isPending || !canBulk('watch')}
                onClick={() => runBulk('watch')}
              >
                Watch
              </Button>
              {anyEditable && (
                <Button
                  type="button"
                  variant="outline"
                  size="small"
                  disabled={bulk.isPending || !canBulk('trash')}
                  onClick={() => runBulk('trash')}
                >
                  Move to trash
                </Button>
              )}
            </>
          )}
          {place === 'trash' && anyEditable && (
            <Button
              type="button"
              variant="outline"
              size="small"
              disabled={bulk.isPending || !canBulk('restore')}
              onClick={() => runBulk('restore')}
            >
              Restore
            </Button>
          )}
          <Button
            type="button"
            variant="invisible"
            size="small"
            onClick={() => setChecked(new Set())}
          >
            Clear selection
          </Button>
        </span>
      </div>
    ) : null

  const page = (
    <TooltipProvider>
      <div
        ref={rootRef}
        className="index-page tw:@container/section-nav"
        style={{ fontFamily: T.font, minWidth: 0 }}
      >
        <div
          className="tw:grid tw:items-start"
          style={{
            gridTemplateColumns: `minmax(0, 1fr)${docked ? ` ${DRAWER_WIDTH}px` : ''}`,
            columnGap: 32,
            rowGap: 16,
            marginBottom: 'calc(-1 * var(--space-10))',
          }}
        >
          <div className="tw:min-w-0" style={{ maxWidth: 'var(--width-wide)' }}>
            <div
              className={
                narrow
                  ? 'tw:mb-6 tw:flex tw:flex-col tw:gap-3'
                  : 'tw:mb-6 tw:flex tw:items-start tw:justify-between tw:gap-3'
              }
            >
              <div className="tw:min-w-0">
                <div className="tw:flex tw:items-center tw:gap-1">
                  <h1 className="page-title tw:flex tw:items-baseline tw:gap-2">
                    {placeTitle}
                    {(isDesignSystems
                      ? designSystems.isSuccess
                      : isContentSystems
                        ? contentSystems.isSuccess
                        : settled && !failed) && (
                      <span
                        className="tw:whitespace-nowrap tw:text-base tw:font-medium tw:tabular-nums"
                        style={{ color: T.textMuted }}
                      >
                        {isDesignSystems
                          ? search.q
                            ? `${designSystemRows.length} of ${allDesignSystems.length}`
                            : allDesignSystems.length
                          : isContentSystems
                            ? search.q
                              ? `${contentSystemRows.length} of ${allContentSystems.length}`
                              : allContentSystems.length
                            : headingCount}
                      </span>
                    )}
                  </h1>
                  {isLibrary && <SystemsExplainerButton />}
                  {!isLibrary && (
                    <ArtifactExamplesButton
                      narrow={narrow}
                      guide={guide}
                      host={instanceSettings?.host}
                    />
                  )}
                </div>
                <p
                  className="page-lede tw:line-clamp-2"
                  title={activeView?.description}
                  style={{ overflowWrap: 'anywhere' }}
                >
                  {placeLede}
                </p>
              </div>
              {isDesignSystems ? (
                narrow && (
                  <Button
                    type="button"
                    variant="primary"
                    size="small"
                    onClick={openNewDesignSystem}
                  >
                    New design system
                  </Button>
                )
              ) : isContentSystems ? (
                narrow && (
                  <Button
                    type="button"
                    variant="primary"
                    size="small"
                    onClick={() => setAddContentSystemOpen(true)}
                  >
                    Add content system
                  </Button>
                )
              ) : (
                <span className="tw:flex tw:shrink-0 tw:items-center tw:gap-2">
                  <Button asChild variant="outline" size="small">
                    <a href={WATCHES_PATH} title="Opens your watches and notification channels">
                      <Bell aria-hidden size={16} />
                      {narrow ? 'Watches' : 'My watches'}
                      <ArrowUpRight aria-hidden size={14} />
                    </a>
                  </Button>
                  {narrow && !nothingAtAll && (
                    <>
                      <NewReportButton />
                      <NewArtifactButton />
                    </>
                  )}
                </span>
              )}
            </div>
            {viewTabs}
            {isDesignSystems && (
              <>
                <div className="fbar fbar--ranked" role="group" aria-label="Find design systems">
                  <div className="fbar__search" role="search">
                    <SearchBox
                      q={search.q}
                      label="Search design systems"
                      placeholder="Search design systems"
                      inputRef={searchRef}
                      onCommit={commitSearch}
                    />
                  </div>
                  <span className="fbar__end tw:flex tw:items-center tw:gap-2">
                    {offerStarters && (
                      <Button
                        type="button"
                        variant="outline"
                        size="small"
                        disabled={importExamples.isPending}
                        title="Ready-made systems such as executive report, technical documentation and academic paper. Adding them leaves the design systems you created untouched."
                        onClick={() => importExamples.mutate()}
                      >
                        {missingExamples > 0
                          ? `Add ${plural(missingExamples, 'starter design system')}`
                          : 'Add the starter design systems'}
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
                  searching={Boolean(search.q)}
                  canAddStarters={offerStarters}
                  selectedKey={search.sel}
                  onSelect={(row) => patch({ sel: designSystemKey(row) })}
                  onNew={openNewDesignSystem}
                  onClearSearch={() => onSearch(placeSearch('design-systems'))}
                />
              </>
            )}
            {isContentSystems && (
              <>
                <div className="fbar fbar--ranked" role="group" aria-label="Find content systems">
                  <div className="fbar__search" role="search">
                    <SearchBox
                      q={search.q}
                      label="Search content systems"
                      placeholder="Search content systems"
                      inputRef={searchRef}
                      onCommit={commitSearch}
                    />
                  </div>
                  <span className="fbar__end tw:flex tw:items-center tw:gap-2">
                    {isAdmin && (
                      <Button
                        type="button"
                        variant="outline"
                        size="small"
                        disabled={importWorkedExamples.isPending}
                        title="Publishes one example artifact per document type and a showcase of the writing styles. Examples someone changed are left alone."
                        onClick={() => importWorkedExamples.mutate()}
                      >
                        {importWorkedExamples.isPending ? 'Adding…' : 'Add worked examples'}
                      </Button>
                    )}
                    {!narrow && (
                      <Button
                        type="button"
                        variant="primary"
                        size="small"
                        onClick={() => setAddContentSystemOpen(true)}
                      >
                        Add content system
                      </Button>
                    )}
                  </span>
                </div>
                <ContentSystemsList
                  rows={contentSystemRows}
                  state={
                    contentSystems.isError
                      ? 'failed'
                      : contentSystems.isPending
                        ? 'loading'
                        : 'ready'
                  }
                  searching={Boolean(search.q)}
                  selectedKey={search.sel}
                  onSelect={(row) => patch({ sel: contentSystemKey(row) })}
                  onAdd={() => setAddContentSystemOpen(true)}
                  onClearSearch={() => onSearch(placeSearch('content-systems'))}
                />
              </>
            )}
            {!isLibrary && !nothingAtAll && (
              <>
                {!editor && (
                  <div
                    className="fbar fbar--ranked"
                    role="group"
                    aria-label="Find artifacts"
                    style={docked ? { flexWrap: 'wrap' } : undefined}
                  >
                    <div className="fbar__search" role="search">
                      <SearchBox
                        q={search.q}
                        label="Search artifacts"
                        placeholder={narrow ? 'Search' : 'Search titles and text'}
                        inputRef={searchRef}
                        onCommit={commitSearch}
                      />
                    </div>
                    {filterButton()}
                    <span className="fbar__end tw:flex tw:items-center tw:gap-2">
                      {displayMenu(docked || narrow)}
                      {!narrow && (
                        <>
                          <NewReportButton />
                          <NewArtifactButton />
                        </>
                      )}
                    </span>
                  </div>
                )}
                {unknownView && (
                  <p className="tw:mb-2 tw:text-sm" style={{ color: T.textSecondary }}>
                    This link comes from a saved view that is not in this browser, so you see its
                    filters only. Save it as a view to keep it.
                  </p>
                )}
                <ViewBar
                  editing={editor}
                  takenNames={savedViews.views.map((v) => v.name)}
                  hasChips={appliedCount(selection) > 0}
                  chips={
                    <FacetChips
                      facets={facets}
                      selection={selection}
                      onChange={setSelection}
                      onEdit={menu.openAt}
                      clearAll={!editor}
                    />
                  }
                  note={viewNote}
                  emptyHint="No filters yet. Use Filter to add some."
                  actions={viewActions}
                  filter={filterButton('add')}
                  tools={displayMenu(true)}
                  narrow={narrow}
                  onCancel={() => {
                    setEditor(null)
                    focusActiveTab()
                  }}
                  onSubmit={(draft) => {
                    if (editor?.mode !== 'edit') return createView(draft)
                    savedViews.update(editor.view.id, {
                      name: draft.name,
                      description: draft.description,
                      search,
                      display,
                    })
                    setEditor(null)
                    clearDraft(editor.view.id)
                    onSearch({ ...search, v: editor.view.id })
                    toast.success(`Saved the view “${draft.name}”`)
                    focusActiveTab()
                  }}
                  onDelete={
                    editor?.mode === 'edit'
                      ? () => {
                          const removed = editor.view
                          const index = savedViews.views.findIndex((v) => v.id === removed.id)
                          savedViews.remove(removed.id)
                          setEditor(null)
                          clearDraft(removed.id)
                          onSearch(placeSearch(placeOf(removed.search)))
                          toast.success(`Deleted the view “${removed.name}”`, {
                            action: {
                              label: 'Undo',
                              onClick: () => {
                                savedViews.restore(removed, index)
                                onSearch({ ...removed.search, v: removed.id })
                              },
                            },
                          })
                          focusActiveTab()
                        }
                      : undefined
                  }
                />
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
            {bulkBar}
            {!isLibrary && <div>{body()}</div>}
            <NewDesignSystemPanel
              key={newDesignSystemOpen ? 'open' : 'closed'}
              open={newDesignSystemOpen}
              onOpenChange={setNewDesignSystemOpen}
              instanceName={instanceName}
              submitting={createDesignSystem.isPending}
              error={newDesignSystemError}
              onCreate={(body) => createDesignSystem.mutate(body)}
            />
            <AddContentSystemPanel
              open={addContentSystemOpen}
              onOpenChange={setAddContentSystemOpen}
              instanceName={instanceName}
            />
          </div>
          {docked && drawerOpen && (
            <aside
              ref={drawerRef}
              tabIndex={-1}
              aria-label={drawerLabel}
              className="tw:sticky tw:top-0 tw:overflow-y-auto"
              style={{
                height: '100vh',
                marginRight: 'calc(-1 * var(--space-4))',
                marginTop: 'calc(-1 * var(--space-4))',
                padding: 'var(--space-4) var(--space-4) var(--space-6)',
                borderLeft: `1px solid ${T.border}`,
                outline: 'none',
              }}
            >
              {renderDrawer(false)}
            </aside>
          )}
        </div>
        {!docked && (
          <SidePanel
            open={drawerOpen}
            onOpenChange={(open) => {
              if (!open) patch({ sel: undefined })
            }}
            title={drawerLabel}
          >
            {renderDrawer(true)}
          </SidePanel>
        )}
        {watchTarget && (
          <WatchChannelDialog
            open={watchDialogOpen}
            onOpenChange={setWatchDialogOpen}
            client={client}
            artifact={watchTarget}
            onWatched={(channelId, madeDefault, events) => {
              setNeedsChannel(false)
              const rest = pendingWatches
              setPendingWatches([])
              if (rest.length > 0)
                void Promise.allSettled(
                  rest.map((row) => watchApi.watch(row.id, channelId, events)),
                ).then((results) => {
                  const lost = results.filter((r) => r.status === 'rejected').length
                  if (lost > 0)
                    toast.error(`${plural(lost, 'artifact')} could not be watched`, {
                      description: 'Try watching them again.',
                    })
                  return refresh()
                })
              toast.success('Watching', {
                id: `watch-${watchTarget.id}`,
                description: (
                  <span>
                    {madeDefault
                      ? 'Later watches go to the same place.'
                      : 'It could not be made your default, so the next watch asks again.'}{' '}
                    <a
                      href={WATCHES_PATH}
                      style={{ color: 'inherit', textDecoration: 'underline' }}
                    >
                      My watches
                    </a>
                  </span>
                ),
              })
              return refresh()
            }}
          />
        )}
        <NewArtifactDialog
          open={newArtifactOpen}
          onOpenChange={(next) => {
            setNewArtifactOpen(next)
            if (!next) setNewArtifactPreset(undefined)
            if (!next) window.setTimeout(() => newArtifactOpener.current?.focus(), 0)
          }}
          client={client}
          publicLinks={instanceSettings?.public_links ?? true}
          defaultVisibility={instanceSettings?.default_visibility ?? 'instance'}
          preset={newArtifactPreset}
        />
        <Toaster />
      </div>
    </TooltipProvider>
  )
  return (
    <NewArtifactContext.Provider value={openNewArtifactDialog}>{page}</NewArtifactContext.Provider>
  )
}
