import { useRouter } from '@tanstack/react-router'
import { AppLink } from '../../patterns/AppLink'
import { Button, ButtonInline, TooltipProvider } from '@keboola/design'
import { DropdownMenu } from '../../patterns/DropdownMenu'
import { toast } from '../../patterns/toast'
import { copyTitledLink } from '../../patterns/useCopy'
import { dialogOpener } from '../../patterns/DialogShell'
import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { ArrowUpRight, ChevronDown, EyeIcon, Sparkles, Trash2Icon } from '@keboola/design/icons'
import { askAgnes } from '../../patterns/askHandoff'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { apiErrorCode, validationMessage } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import {
  AskAgnesButton,
  ConfirmAction,
  FacetChips,
  DisplayMenu,
  FacetFilter,
  IndexBody,
  NothingFound,
  PageHeader,
  PrimaryActionButton,
  SidePanel,
  StateView,
  useFacetMenu,
  LoadMore,
  LoadMoreOnScroll,
  ViewBar,
  type OverflowMenuItem,
} from '../../patterns'
import { appliedCount, applyFacets, type FacetSelection } from '../../patterns/facets'
import {
  unpublishedArtifactIds,
  useMyWorkingCopies,
  WorkingCopiesSection,
} from '../artifact-editor/WorkingCopiesSection'
import { listWords } from './format'
import { useElementHeight } from '../../patterns/useElementHeight'
import { T } from './styles'
import type { ArtifactRowData, FacetQuery } from './types'
import {
  KEYS,
  NEW_REPORT_PATH,
  WATCHES_PATH,
  artifactsFiltersApi,
  isNoDefaultChannel,
  type FiltersApi,
} from './api'
import { takePreparedArtifactsFirstPage } from './firstPage'
import {
  ArtifactCard,
  toggleCheck,
  columns,
  openByModifier,
  ownerName,
  readerUrl,
  type RowContext,
} from './columns'
import {
  DesignSystemDetails,
  NewDesignSystemPanel,
  matchesDesignSystem,
  type DesignSystemRow,
} from './DesignSystems'
import {
  DEFAULT_DISPLAY,
  ArtifactDisplayMenu,
  GROUP_LABELS,
  groupRows,
  spaceGroups,
  isDefaultDisplay,
  useLayout,
  shows,
  useDisplay,
  type DisplayPrefs,
} from './Display'
import { ArtifactExamples, ArtifactExamplesButton, useArtifactsGuide } from './ArtifactExamples'
import { ArtifactPreview, canPreview, isScreenshot } from './ArtifactPreview'
import { GRID_CARD_WIDTH, useSeenCards, useThumbs } from './thumbs'
import {
  AddContentSystemPanel,
  ContentSystemDetails,
  contentSystemSel,
  matchesContentSystem,
  SystemsExplainerButton,
  type ContentSystemRow,
} from './ContentSystems'
import { AppPreview } from './AppPreview'
import { dataAppsApi } from '../data-apps-index/api'
import { dataAppDetailApi } from '../data-app-detail/api'
import {
  LINK_APP_HINT,
  newAppHint,
  NewAppDialog,
  type NewAppKind,
} from '../data-apps-index/NewAppDialog'
import {
  APP,
  KIND_HINTS,
  PAGE,
  SPACE,
  appDetailsHref,
  appSettingsInAgnesHref,
  appOpenHref,
  appInPlace,
  appLabelsOn,
  appMatches,
  appToRow,
  canOpenApp,
  mergeRows,
  mergeTagCounts,
} from './appRows'
import { findSystem, SystemsList, systemSel, unlistedDesignSystemRef } from './Systems'
import { NewArtifactButton, NewArtifactContext, NewReportButton } from './Menus'
import { SearchBox } from './SearchBox'
import { useRecentlyOpened } from './RecentlyOpened'
import { recentArtifactsApi } from './recentApi'
import { SearchModeBadge } from './SearchModeBadge'
import {
  collapsedRows,
  collapsesSearch,
  expandedCount,
  moreResultsLabel,
  SEARCH_VISIBLE,
} from './searchPaging'
import { NewArtifactDialog } from './NewArtifactDialog'
import { AddToSpaceDialog, canEditSomeSpace, useSpaces } from './AddToSpaceDialog'
import { NewSheetDialog } from '../artifact-sheet/NewSheetDialog'
import { NewSpaceDialog } from './NewSpaceDialog'
import { ImportKnowledgePanel } from './ImportKnowledgePanel'
import { WatchChannelDialog } from './WatchChannelDialog'
import { ShareDialog } from '../share-dialog/ShareDialog'
import { DataAppShareDialog } from '../data-app-detail/DataAppShareDialog'
import { SHARING_QUERY_KEYS } from '../data-app-detail/keys'
import { ArtifactQuickLook } from './ArtifactQuickLook'
import { watchChannelApi } from './watchChannelApi'
import type { TagCount } from './TagsField'
import {
  ArtifactViewTabs,
  ClassicViewBar,
  hasViewChanges,
  keepingHiddenStatus,
  sameDisplay,
  sameSearch,
  shownView,
  viewSearch,
  useSavedViews,
  type SavedView,
} from './Views'
import { APP_ONLY_FACETS, PAGE_ONLY_FACETS, rowFacets } from './rowFacets'
import { rowTarget } from '../artifact-brain/types'
import { useMarkFinal } from '../artifact-brain/useMarkFinal'
import { artifactStatusOn } from '../artifact-detail/settings'
import {
  AskSearchField,
  AskSearchHint,
  useAskSearch,
  type IndexAsk,
} from '../../patterns/AskSearch'
import { useLookNext } from '../../patterns/look'
import { looksLikeAsk, parseAsk, understood } from '../../patterns/askQuery'
import { rememberScroll, useReturnScroll } from './returnScroll'
import { TagPicker } from './TagsField'
import {
  PLACE_DESCRIPTIONS,
  SYSTEMS_SHORT_DESCRIPTION,
  PLACE_TITLES,
  ROW_LIMIT,
  SORT_LABELS,
  clearFilters,
  joinValues,
  splitValues,
  tagsOf,
  isFiltered,
  isSentToMe,
  listQuery,
  pagedListQuery,
  ARTIFACT_LIST_PAGE_SIZE,
  originFacetQuery,
  spaceFacetQuery,
  ownerIdsToNames,
  YOU,
  REPORT,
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
import { ALL_ARTIFACTS_HREF } from './rememberedPlace'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { useBrand } from '../../brand'

const NARROW_QUERY = '(max-width: 760px)'
const COMPACT_TABLE_MAX = 1100
const DOCK_MIN = 1100
const DRAWER_WIDTH = 400
const AUTO_PAGES = 4
const RENDER_STEP = ARTIFACT_LIST_PAGE_SIZE
const EXAMPLES_NOTES: Partial<Record<Place, string>> = {
  mine: 'You have not published any artifacts yet.',
}

type BulkAction = 'final' | 'draft' | 'watch' | 'tag' | 'trash' | 'restore'

const BULK_DONE: Record<BulkAction, string> = {
  final: 'marked as final',
  draft: 'reopened as a draft',
  watch: 'watched',
  tag: 'labelled',
  trash: 'moved to trash',
  restore: 'restored',
}

const APP_BULK_WORDS: Record<BulkAction, string> = {
  final: 'marked as final',
  draft: 'reopened as drafts',
  watch: 'watched',
  tag: 'labelled',
  trash: 'moved to trash',
  restore: 'restored',
}

export function bulkEligible(action: BulkAction, row: ArtifactRowData): boolean {
  if (row.app) return action === 'tag' && row.my_tags != null
  const trashed = row.status === 'trashed'
  const canEdit = row.capabilities?.edit === true
  if (action === 'watch') return !row.i_watch && !trashed
  if (action === 'tag') return !trashed
  if (action === 'restore') return canEdit && trashed
  if (action === 'final' || action === 'draft')
    return canEdit && (row.status === 'draft' || row.status === 'final') && row.status !== action
  return canEdit && !trashed
}

function appsSelectionNote(rows: readonly ArtifactRowData[], appsChecked: number): string {
  const labellable = rows.every((row) => !row.app || bulkEligible('tag', row))
  if (appsChecked === rows.length)
    return labellable
      ? 'Apps can only be labelled in bulk. Open one for other changes.'
      : "Apps can't be changed together yet. Open one to change it."
  return labellable
    ? `${pluralize(appsChecked, 'app')} selected: only adding a label changes apps, the other actions change pages only.`
    : `${pluralize(appsChecked, 'app')} selected: these actions change pages only.`
}

function withoutAppFacets(selection: FacetSelection): FacetSelection {
  const kinds = (selection.kind ?? []).filter((kind) => kind !== APP)
  const rest = Object.entries(selection).filter(([key]) => key !== 'kind' && key !== 'hosting')
  return Object.fromEntries(kinds.length > 0 ? [...rest, ['kind', kinds]] : rest)
}

function readableError(error: unknown): string {
  const validation = validationMessage(error)
  if (validation) return validation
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

export function spaceLabel(
  id: string,
  counted: readonly { space: string; title: string }[] | null | undefined,
  known?: (id: string) => string,
): string {
  const title = counted?.find((s) => s.space === id)?.title ?? known?.(id)
  if (title && title !== id) return title
  return counted ? 'A space you can’t open' : id
}

function useFacets(api: FiltersApi, query: FacetQuery, enabled = true) {
  return useQuery({
    enabled,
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
  defaultEntry?: boolean
  isAdmin: boolean
  instanceName: string
  instanceSettings?: ArtifactSettings
  appTrash?: boolean
  newArtifactRequest?: number
  importOutcome?: string | null
  canChat?: boolean
  agentProfiles: boolean
  recentlyOpened?: boolean
  appsInAgnes?: boolean
  onSearch: (next: FiltersSearch, options?: { replace?: boolean }) => void
}

export interface ArtifactSettings {
  space_reader_enabled?: boolean
  web_editor?: boolean
  sheets?: boolean
  static_previews?: boolean
  public_links: boolean
  status_enabled?: boolean
  default_visibility: 'instance' | 'public'
  host: string | null
  origin?: string | null
  apps?: boolean
  viewer?: boolean
  metric_governance?: boolean
  confluence_import_enabled?: boolean
  brain_available?: boolean
}

const SEEN_OWNERS = new Map<string, Set<string>>()

export function ArtifactsFiltersPage({
  client,
  search: routedSearch,
  currentUserId: me,
  defaultEntry = false,
  isAdmin,
  instanceName,
  instanceSettings,
  appTrash = false,
  newArtifactRequest = 0,
  importOutcome = null,
  canChat = false,
  agentProfiles,
  recentlyOpened = false,
  appsInAgnes = false,
  onSearch,
}: ArtifactsFiltersPageProps) {
  const brand = useBrand()
  const reportsOn = instanceSettings?.metric_governance === true
  const statusOn = artifactStatusOn(instanceSettings)
  const staleReport = !reportsOn && splitValues(routedSearch.kind).includes(REPORT)
  const search = useMemo<FiltersSearch>(() => {
    if (!staleReport) return routedSearch
    const kept = splitValues(routedSearch.kind).filter((kind) => kind !== REPORT)
    return { ...routedSearch, kind: joinValues(kept) }
  }, [staleReport, routedSearch])
  useEffect(() => {
    if (staleReport) onSearch(search, { replace: true })
  }, [staleReport, search, onSearch])
  const api = useMemo(() => artifactsFiltersApi(client), [client])
  const watchApi = useMemo(() => watchChannelApi(client), [client])
  const queryClient = useQueryClient()
  const lookNext = useLookNext()
  const narrow = useNarrow()
  const rootRef = useRef<HTMLDivElement | null>(null)
  const width = useWidth(rootRef)
  const compactTable = width !== null && width < COMPACT_TABLE_MAX
  const searchRef = useRef<HTMLInputElement | null>(null)
  const place = placeOf(search)
  const isRecent = place === 'recent' && recentlyOpened
  const recentApi = useMemo(() => recentArtifactsApi(client), [client])
  const recent = useRecentlyOpened(
    recentApi,
    isRecent,
    search.q ?? '',
    (next) => patch({ q: next || undefined }, { replace: true }),
    me,
    narrow,
    statusOn,
  )
  const selectedTags = tagsOf(search)
  const [baseDisplay, setBaseDisplay] = useDisplay(place)
  const [layout, setLayout] = useLayout()
  const shownLayout = narrow ? 'list' : layout
  const savedViews = useSavedViews(me)
  const activeView = search.v ? savedViews.views.find((v) => v.id === search.v) : undefined
  const unknownView = Boolean(search.v) && !activeView
  const [drafts, setDrafts] = useState<
    Record<string, { search?: FiltersSearch; display?: DisplayPrefs }>
  >({})
  const chosenDisplay = activeView
    ? (drafts[activeView.id]?.display ?? activeView.display)
    : baseDisplay
  const display: DisplayPrefs =
    statusOn || chosenDisplay.group !== 'status'
      ? chosenDisplay
      : { ...chosenDisplay, group: 'none' }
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
  const shownActive = activeView ? shownView(activeView, statusOn) : undefined
  const viewChanged = shownActive
    ? !sameSearch(search, shownActive.search) || !sameDisplay(display, shownActive.display)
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
  const [viewDraftDirty, setViewDraftDirty] = useState(false)
  const [pendingLeave, setPendingLeave] = useState<(() => void) | null>(null)
  const [editor, setEditor] = useState<
    { mode: 'create' } | { mode: 'edit'; view: SavedView } | null
  >(null)
  const placeTitle = activeView?.name ?? PLACE_TITLES[place]
  const placeLede = activeView
    ? (activeView.description ?? `A view you saved, starting from ${PLACE_TITLES[place]}.`)
    : place === 'systems' && lookNext
      ? SYSTEMS_SHORT_DESCRIPTION
      : PLACE_DESCRIPTIONS[place]
  const sharedPlace = place === 'shared'
  const patch = (next: Partial<FiltersSearch>, options?: { replace?: boolean }) =>
    onSearch({ ...search, ...(unknownView ? { v: undefined } : {}), ...next }, options)

  const [askDraft, setAskDraft] = useState<string | null>(null)
  const askReady = useRef<(text: string) => boolean>(() => false)
  const commitSearch = (next: string) => {
    if (askReady.current(next)) {
      setAskDraft(next)
      return
    }
    setAskDraft(null)
    commitQuery(next)
  }
  const commitQuery = (next: string) =>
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

  const [checked, setChecked] = useState<ReadonlySet<string>>(new Set())
  const allPlace = useFacets(
    api,
    { view: 'all', include_trashed: false },
    menu.open || selectedTags.length > 0 || display.group === 'tags' || checked.size > 0,
  )

  const originOn = instanceSettings?.confluence_import_enabled === true
  const isLibrary = place === 'systems'
  const spacesOn = instanceSettings?.space_reader_enabled === true && !isLibrary
  const effective = {
    ...search,
    origin: originOn || search.origin === 'brain' ? search.origin : undefined,
    space: spacesOn ? search.space : undefined,
  }
  const spacesFirst = !search.sort && !search.q && display.group === 'none'
  const query = pagedListQuery(effective, spacesOn && spacesFirst)
  const originCounts = useFacets(
    api,
    originFacetQuery(query),
    originOn && (menu.open || Boolean(search.origin)),
  )
  const spaceCounts = useFacets(
    api,
    spaceFacetQuery(query),
    spacesOn && (menu.open || Boolean(search.space)),
  )
  const spaceTitles = useRef(new Map<string, string>())
  const docked = (width === null || width >= DOCK_MIN) && isLibrary && Boolean(search.sel)
  const legacySel = !isLibrary ? search.sel : undefined
  const legacyBack = encodeURIComponent(searchHref({ ...search, sel: undefined }))
  useEffect(() => {
    if (legacySel)
      window.location.replace(`/artifacts/${encodeURIComponent(legacySel)}?return=${legacyBack}`)
  }, [legacySel, legacyBack])
  const list = useInfiniteQuery({
    queryKey: KEYS.list(query),
    queryFn: async ({ pageParam }) =>
      (defaultEntry &&
        pageParam === 0 &&
        (await takePreparedArtifactsFirstPage(queryClient, api, query))) ||
      api.list({ ...query, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => {
      const count = pages.reduce((n, page) => n + page.data.length, 0)
      return last.data.length > 0 && count < last.total ? count : undefined
    },
    placeholderData: keepPreviousData,
    refetchOnWindowFocus: false,
    enabled: !isLibrary && place !== 'recent',
  })
  const appsMerged = instanceSettings?.apps === true
  const appsPlace = appsMerged && ['all', 'mine', 'shared', 'instance'].includes(place)
  const appsClient = useMemo(() => dataAppsApi(client), [client])
  const appDetailApi = useMemo(() => dataAppDetailApi(client), [client])
  const apps = useQuery({
    queryKey: ['data-apps'],
    queryFn: () => appsClient.list(),
    staleTime: 30_000,
    enabled: appsMerged,
  })
  const trashedApps = useQuery({
    queryKey: ['data-apps', 'trashed'],
    queryFn: () => appsClient.list(true),
    staleTime: 30_000,
    enabled: appTrash && place === 'trash',
  })
  const tags: TagCount[] = useMemo(
    () => mergeTagCounts(allPlace.data?.my_labels ?? [], apps.data?.apps ?? []),
    [allPlace.data, apps.data],
  )
  const labelledApps = appLabelsOn(apps.data?.apps ?? [])
  const pageOnlyFacets = labelledApps
    ? new Set([...PAGE_ONLY_FACETS].filter((key) => key !== 'tags'))
    : PAGE_ONLY_FACETS
  const appRows = useMemo(
    () =>
      appsPlace
        ? (apps.data?.apps ?? [])
            .filter((app) => appInPlace(place, app, me) && appMatches(app, search.q))
            .map(appToRow)
        : appTrash && place === 'trash'
          ? (trashedApps.data?.apps ?? []).filter((app) => appMatches(app, search.q)).map(appToRow)
          : [],
    [apps.data, trashedApps.data, appsPlace, appTrash, place, me, search.q],
  )
  const placeTabs: Place[] = [
    'all',
    'mine',
    'shared',
    'watching',
    ...(isAdmin ? ['instance' as const] : []),
  ]
  const placeTotals = useQueries({
    queries: placeTabs.map((target) => {
      const scoped = listQuery(placeSearch(target))
      const base: FacetQuery =
        scoped.include_trashed === false
          ? { view: scoped.view, include_trashed: false }
          : { view: scoped.view }
      const query: FacetQuery = scoped.watching ? { ...base, watching: true } : base
      return {
        queryKey: KEYS.facets(query),
        queryFn: () => api.facets(query),
        staleTime: 60_000,
        enabled: appsMerged,
      }
    }),
  })
  const tabPlaces: Place[] = recentlyOpened
    ? [...placeTabs.slice(0, 4), 'recent', ...placeTabs.slice(4)]
    : placeTabs
  const placeCounts: Partial<Record<Place, number>> = {}
  placeTabs.forEach((target, i) => {
    const total = placeTotals[i]?.data?.total
    if (total === undefined || !apps.isFetched) return
    const appCount = (apps.data?.apps ?? []).filter((app) => appInPlace(target, app, me)).length
    placeCounts[target] = total + appCount
  })
  if (isRecent && recent.count !== undefined) placeCounts.recent = recent.count
  const [creatingApp, setCreatingApp] = useState<NewAppKind | null>(null)
  const designSystems = useQuery({
    queryKey: KEYS.designSystems,
    queryFn: api.designSystems,
    staleTime: 30_000,
  })
  const contentSystems = useQuery({
    queryKey: KEYS.contentSystems,
    queryFn: api.contentSystems,
    enabled: isLibrary,
    staleTime: 5 * 60_000,
  })
  const allContentSystems: ContentSystemRow[] =
    (contentSystems.data as { content_systems?: ContentSystemRow[] } | undefined)
      ?.content_systems ?? []
  const contentSystemRows = allContentSystems.filter((row) => matchesContentSystem(row, search.q))
  const listedDesignSystems: DesignSystemRow[] = designSystems.data?.data ?? []
  const unlistedDesignRef =
    isLibrary && designSystems.data
      ? unlistedDesignSystemRef(search.sel, listedDesignSystems)
      : undefined
  const linkedDesignSystem = useQuery({
    queryKey: KEYS.designSystem(unlistedDesignRef ?? ''),
    queryFn: () => api.designSystem(unlistedDesignRef ?? ''),
    enabled: Boolean(unlistedDesignRef),
    staleTime: 30_000,
    retry: false,
  })
  const linkedDesignRow = unlistedDesignRef ? linkedDesignSystem.data : undefined
  const allDesignSystems: DesignSystemRow[] = linkedDesignRow
    ? [...listedDesignSystems, linkedDesignRow]
    : listedDesignSystems
  const designSystemRows = allDesignSystems.filter((row) => matchesDesignSystem(row, search.q))
  const selectedSystem = isLibrary
    ? findSystem(search.sel, allDesignSystems, allContentSystems)
    : undefined
  const selectedContentSystem = selectedSystem?.kind === 'content' ? selectedSystem.row : undefined
  const selectedDesignSystem = selectedSystem?.kind === 'design' ? selectedSystem.row : undefined
  const selectedLibraryRow = selectedSystem
  const linkedSelection = useRef(search.sel)
  const libraryLoaded =
    !designSystems.isPending && !contentSystems.isPending && !linkedDesignSystem.isLoading
  const selectedSel = selectedLibraryRow ? systemSel(selectedLibraryRow) : undefined
  useEffect(() => {
    if (!isLibrary || !libraryLoaded) return
    if (!selectedSel || !search.sel) {
      linkedSelection.current = undefined
      return
    }
    const key = search.sel
    const timer = window.setTimeout(() => {
      const card = document
        .querySelector<HTMLElement>(`[data-row-title="${CSS.escape(selectedSel)}"]`)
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
  }, [isLibrary, libraryLoaded, selectedSel, search.sel])
  const examples = useQuery({
    queryKey: KEYS.designSystemExamples,
    queryFn: api.designSystemExamples,
    enabled: isAdmin && isLibrary,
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
  const ownerNamed = ownerIdsToNames(search.owner, loaded, (row) => ownerName(row, me, lookNext))
  const renameOwner = useRef(patch)
  renameOwner.current = patch
  useEffect(() => {
    if (ownerNamed) renameOwner.current({ owner: ownerNamed }, { replace: true })
  }, [ownerNamed])
  const pageRows = sharedPlace ? loaded.filter(isSentToMe) : loaded
  const baseRows = mergeRows(pageRows, appRows, sortOf(search), search.q)
  const truncated = list.hasNextPage
  const filterWindowQuery = { ...query, limit: ROW_LIMIT, sort: sortOf(search) }
  const needsFilterWindow =
    menu.open &&
    !isLibrary &&
    !isRecent &&
    (query.limit ?? ROW_LIMIT) < ROW_LIMIT &&
    (list.isPending || list.isPlaceholderData || (truncated && loaded.length < ROW_LIMIT))
  const filterWindow = useQuery({
    queryKey: [...KEYS.list(filterWindowQuery), 'filter-options'],
    queryFn: () => api.list(filterWindowQuery),
    enabled: needsFilterWindow,
    staleTime: 30_000,
  })
  const optionRows = filterWindow.data?.data
  const filterRows = optionRows
    ? Array.from(
        new Map<string, ArtifactRowData>([
          ...(sharedPlace ? optionRows.filter(isSentToMe) : optionRows).map(
            (row) => [row.id, row] as const,
          ),
          ...baseRows.map((row) => [row.id, row] as const),
        ]).values(),
      )
    : baseRows
  const filterQueries = [
    allPlace,
    ...(needsFilterWindow ? [filterWindow] : []),
    ...(originOn ? [originCounts] : []),
    ...(spacesOn ? [spaceCounts] : []),
  ]
  const filterOptionsLoading = filterQueries.some((result) => !result.data && result.isFetching)
  const failedFilterQueries = filterQueries.filter((result) => result.isError && !result.data)
  const retryFilterOptions = failedFilterQueries.length
    ? () => failedFilterQueries.forEach((result) => void result.refetch())
    : undefined
  const appsOff = !appsMerged || apps.data?.enabled === false
  const statusColumn = statusOn || !appsOff
  const itemNoun = 'artifact'
  const kinds = lookNext || appsMerged
  const kindOptions = [
    PAGE,
    ...(spacesOn ? [SPACE] : []),
    ...(reportsOn ? [REPORT] : []),
    ...(appsOff ? [] : [APP]),
  ]
  const facets = rowFacets(
    me,
    place,
    {
      match: search.tagmatch ?? 'all',
      onMatchChange: (match) =>
        patch({ tagmatch: match === 'any' ? 'any' : undefined }, { replace: true }),
      topicMatch: search.topicmatch ?? 'any',
      onTopicMatchChange: (match) =>
        patch({ topicmatch: match === 'all' ? 'all' : undefined }, { replace: true }),
    },
    undefined,
    lookNext,
    statusOn,
  )
    .filter(
      (f) =>
        !(appsOff && !reportsOn && !spacesOn && f.key === 'kind') &&
        !(APP_ONLY_FACETS.has(f.key) && (appsOff || (appRows.length === 0 && !search[f.key]))) &&
        !(f.key === 'state' && !statusOn && appsOff),
    )
    .filter((f) => originOn || f.key !== 'origin')
    .map((f) => (f.key === 'kind' ? { ...f, order: kindOptions, options: kindOptions } : f))
    .map((f) =>
      f.key === 'origin'
        ? {
            ...f,
            options: originCounts.data?.origins?.map((o) => o.origin),
            counts: originCounts.data
              ? Object.fromEntries(
                  (originCounts.data.origins ?? []).map((o) => [o.origin, o.count]),
                )
              : undefined,
          }
        : f.key === 'space'
          ? {
              ...f,
              options: spaceCounts.data?.spaces?.map((s) => s.space),
              counts: spaceCounts.data
                ? Object.fromEntries((spaceCounts.data.spaces ?? []).map((s) => [s.space, s.count]))
                : undefined,
              display: (id: string) =>
                spaceLabel(
                  id,
                  spaceCounts.data?.spaces,
                  (key) => spaceTitles.current.get(key) ?? f.display?.(key) ?? key,
                ),
            }
          : f,
    )
  const selection = appsOff ? withoutAppFacets(selectionOf(search)) : selectionOf(search)
  for (const row of baseRows) {
    const name = ownerName(row, me, lookNext)
    if (name === YOU) continue
    const seen = SEEN_OWNERS.get(me ?? '') ?? new Set<string>()
    seen.add(name)
    SEEN_OWNERS.set(me ?? '', seen)
  }
  const owners = [...(SEEN_OWNERS.get(me ?? '') ?? [])]
  const ask: IndexAsk = {
    vocabulary: {
      kinds: {
        page: PAGE,
        artifact: PAGE,
        ...(spacesOn ? { space: SPACE } : {}),
        report: reportsOn ? REPORT : PAGE,
        deck: PAGE,
        document: PAGE,
        doc: PAGE,
        ...(appsOff ? {} : { app: APP, dashboard: APP, tool: APP }),
      },
      people: owners.map((name) => ({
        id: name,
        name: name.includes('@')
          ? (name.split('@')[0] ?? name)
              .split(/[._-]+/)
              .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
              .join(' ')
          : name,
      })),
      scopes: { mine: 'mine', shared: 'shared', watching: 'watching' },
      sinceBuckets: [1, 7, 30],
      labels: { kind: 'Kind', person: 'Owner', since: 'Edited', text: 'Search' },
    },
    apply: (intent) => {
      const base = intent.scope ? placeSearch(intent.scope as Place) : placeSearch(place)
      const next: Record<string, string[]> = {}
      if (intent.kinds.length) next.kind = intent.kinds
      if (intent.people.length) next.owner = intent.people
      if (intent.sinceDays !== null)
        next.edited = [
          intent.sinceDays <= 1 ? 'Today' : intent.sinceDays <= 7 ? 'Last 7 days' : 'Last 30 days',
        ]
      onSearch(withSelection({ ...base, q: intent.text || undefined }, next))
    },
  }
  askReady.current = (text) =>
    lookNext && looksLikeAsk(text) && understood(parseAsk(text, ask.vocabulary))
  const toolbarRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const onScroll = () => {
      const bar = toolbarRef.current
      if (!bar) return
      bar.toggleAttribute('data-stuck', bar.getBoundingClientRect().top <= 0.5)
    }
    window.addEventListener('scroll', onScroll, { capture: true, passive: true })
    return () => window.removeEventListener('scroll', onScroll, { capture: true })
  }, [])
  const router = useRouter({ warn: false }) as ReturnType<typeof useRouter> | undefined
  const askState = useAskSearch(askDraft ?? search.q, ask, () => setAskDraft(null))
  const rows = applyFacets(baseRows, facets, selection)
  for (const row of baseRows) {
    if (row.is_space && row.title) spaceTitles.current.set(row.id, row.title)
    for (const space of row.spaces ?? []) spaceTitles.current.set(space.id, space.title)
  }
  for (const space of spaceCounts.data?.spaces ?? [])
    if (space.title && space.title !== space.space)
      spaceTitles.current.set(space.space, space.title)
  const spaceTitle = search.space ? spaceTitles.current.get(search.space) : undefined
  const total = rows.length
  const trashAppsPlace = appTrash && place === 'trash'
  const trashAppsFailed = trashAppsPlace && trashedApps.isError && trashedApps.data === undefined
  const appsFailed = (appsPlace && apps.isError && apps.data === undefined) || trashAppsFailed
  const loading =
    list.isPending || (appsPlace && apps.isPending) || (trashAppsPlace && trashedApps.isPending)
  const settled = !loading && !list.isPlaceholderData
  const failed = (list.isError && !list.isFetchNextPageError) || appsFailed
  const listError = list.error
  const invalidFilters =
    listError instanceof ApiError && (listError.status === 400 || listError.status === 422)
  const refused = apiErrorCode(listError) === 'super_admin_required'
  const superAdmins = useQuery({
    queryKey: KEYS.superAdmins,
    queryFn: api.superAdmins,
    enabled: refused,
    staleTime: 5 * 60_000,
  })
  const superAdminNames = (superAdmins.data?.super_admins ?? [])
    .map((person) => (person.name ? `${person.name} (${person.email})` : person.email))
    .join(', ')
  const filtered = isFiltered(search)
  const nothingAtAll = settled && !failed && baseRows.length === 0 && !filtered && place === 'all'
  const examplesPlace = place === 'all' || place === 'mine'
  const showExamples = examplesPlace && !filtered && !activeView && settled && !failed
  const [guideRequested, setGuideRequested] = useState(false)
  const guide = useArtifactsGuide(api, !isLibrary && guideRequested)
  useReturnScroll(settled && (!appsMerged || !apps.isPending), !isLibrary)

  const serverNarrowed =
    listQuery(effective).tag !== undefined ||
    listQuery(effective).keyword !== undefined ||
    listQuery(effective).report !== undefined
  const placeTotal =
    sharedPlace || serverNarrowed || list.isPlaceholderData || listTotal === undefined
      ? undefined
      : listTotal + appRows.length
  const ofTotal = placeTotal ?? (truncated ? undefined : sharedPlace ? baseRows.length : total)
  const headingCount =
    filtered && truncated
      ? `${total}+`
      : filtered && ofTotal !== undefined && ofTotal !== total
        ? `${total} of ${ofTotal}`
        : truncated && ofTotal === undefined
          ? `${total}+`
          : (ofTotal ?? total)

  const pageOnlyActive = facets.filter(
    (f) => pageOnlyFacets.has(f.key) && (selection[f.key]?.length ?? 0) > 0,
  )
  const appsHiddenBy =
    pageOnlyActive.length > 0 &&
    applyFacets(
      appRows,
      facets.filter((f) => !pageOnlyFacets.has(f.key)),
      selection,
    ).length > 0
      ? pageOnlyActive.map((f) => f.label)
      : []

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

  const relaxCandidates: { label: string; next: FiltersSearch; total: number }[] = facets
    .filter((f) => (selection[f.key]?.length ?? 0) > 0)
    .filter((f) => f.key !== 'tags' || listQuery(effective).tag === undefined)
    .filter((f) => f.key !== 'topic' || listQuery(effective).keyword === undefined)
    .map((f) => {
      const rest = { ...selection }
      delete rest[f.key]
      return {
        label: `“${f.label}: ${(selection[f.key] ?? []).map(f.display ?? ((v) => v)).join(', ')}”`,
        next: withSelection(search, rest),
        total: applyFacets(baseRows, facets, rest).length,
      }
    })
  const bestRelax = relaxCandidates.filter((c) => c.total > 0).sort((a, b) => b.total - a.total)[0]

  const createDesignSystem = useMutation({
    mutationFn: api.createDesignSystem,
    onSuccess: (created) => {
      setNewDesignSystemOpen(false)
      setNewDesignSystemError(null)
      toast.success(`Created ${created.name ?? created.slug}`)
      onSearch({ view: 'systems', sel: created.slug ? `design:${created.slug}` : undefined })
      return queryClient.invalidateQueries({ queryKey: KEYS.designSystems })
    },
    onError: (error) =>
      setNewDesignSystemError(
        error instanceof ApiError && error.status === 409
          ? 'A design system with this short name already exists.'
          : error instanceof Error
            ? readableError(error)
            : 'The design system could not be created.',
      ),
  })
  const importExamples = useMutation({
    mutationFn: api.importDesignSystemExamples,
    onSuccess: (result) => {
      toast.success(`Added ${pluralize(result.imported.length, 'starter design system')}`)
      return queryClient.invalidateQueries({ queryKey: KEYS.designSystems })
    },
    onError: (error) => toast.error(readableError(error)),
  })
  const openNewDesignSystem = () => {
    setNewDesignSystemError(null)
    setNewDesignSystemOpen(true)
  }
  const [addContentSystemOpen, setAddContentSystemOpen] = useState(false)
  const importOn = isAdmin && instanceSettings?.confluence_import_enabled === true
  const [importOpen, setImportOpen] = useState(importOutcome != null)
  const importWorkedExamples = useMutation({
    mutationFn: api.importContentSystemExamples,
    onSuccess: (result) => {
      const parts = [
        result.imported.length > 0 && `added ${pluralize(result.imported.length, 'example')}`,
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
  const [newSpaceOpen, setNewSpaceOpen] = useState(false)
  const [spacing, setSpacing] = useState<ArtifactRowData[] | null>(null)
  const spaceList = useSpaces(client, false)
  const allSpacesLoaded =
    place === 'all' &&
    query.sort === 'spaces_first' &&
    !filtered &&
    list.isSuccess &&
    !list.isPlaceholderData &&
    (!truncated || loaded.some((row) => !row.is_space))
  const knownSpaces =
    spaceList.data ?? (allSpacesLoaded ? loaded.filter((row) => row.is_space) : undefined)
  const canAddToSpace = spacesOn && (!knownSpaces || canEditSomeSpace(knownSpaces))
  const [newSheetOpen, setNewSheetOpen] = useState(false)
  const [bulkRef, bulkHeight] = useElementHeight()
  const [newArtifactPreset, setNewArtifactPreset] = useState<
    { contentSystem?: string; writingStyle?: string; designSystem?: string } | undefined
  >(undefined)
  const openNewArtifactWith = (preset: {
    contentSystem?: string
    writingStyle?: string
    designSystem?: string
  }) => {
    setNewArtifactPreset(preset)
    newArtifactOpener.current = dialogOpener()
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
    newArtifactOpener.current = dialogOpener()
    setNewArtifactOpen(true)
  }
  const openNewSpaceDialog = () => {
    newArtifactOpener.current = dialogOpener()
    setNewSpaceOpen(true)
  }
  const openNewSheetDialog = () => {
    newArtifactOpener.current = dialogOpener()
    setNewSheetOpen(true)
  }
  const [needsChannel, setNeedsChannel] = useState(false)
  const [watchTarget, setWatchTarget] = useState<{
    id: string
    title: string
    canManage: boolean
  } | null>(null)
  const [watchDialogOpen, setWatchDialogOpen] = useState(false)
  const [shareTarget, setShareTarget] = useState<ArtifactRowData | null>(null)
  const [quickLookId, setQuickLookId] = useState<string | null>(null)
  const viewer = instanceSettings?.viewer === true
  const lookableIds = useRef<Set<string>>(new Set())
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== ' ' || event.metaKey || event.ctrlKey || event.altKey) return
      const target = event.target instanceof HTMLElement ? event.target : null
      const id = target?.closest<HTMLElement>('[data-row-title]')?.dataset.rowTitle
      if (!id || !lookableIds.current.has(id)) return
      event.preventDefault()
      setQuickLookId(id)
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [])
  const [pendingWatches, setPendingWatches] = useState<ArtifactRowData[]>([])
  const refresh = () => queryClient.invalidateQueries({ queryKey: KEYS.all })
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
        setWatchTarget({
          id: row.id,
          title: row.title || 'Untitled artifact',
          canManage: row.capabilities?.edit === true,
        })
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
              <AppLink
                href={WATCHES_PATH}
                style={{ color: 'inherit', textDecoration: 'underline' }}
              >
                Change
              </AppLink>
            </span>
          ),
          action: { label: 'Undo', onClick: () => watch.mutate({ ...row, i_watch: true }) },
        })
      return refresh()
    },
  })
  const finalSkipped = useRef(0)
  const markFinal = useMarkFinal(client, {
    note: () => {
      const n = finalSkipped.current
      return n > 0
        ? `${pluralize(n, 'artifact')} left as ${pluralWord(n, 'it was', 'they were')}: already done, or you cannot change ${pluralWord(n, 'it', 'them')}`
        : undefined
    },
    onDone: (ids) => {
      const done = new Set(ids)
      setChecked((prev) => new Set([...prev].filter((id) => !done.has(id))))
      refresh()
    },
  })
  const finalTarget = (row: ArtifactRowData) =>
    rowTarget(row, {
      userId: me,
      isAdmin,
      available: instanceSettings?.brain_available === true,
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
    mutationFn: async (row: ArtifactRowData) => {
      if (row.app) await appDetailApi.restore(row.app.slug)
      else await api.restore(row.id)
    },
    onSuccess: (_d, row) => {
      toast.success(row.app ? 'Restored from trash' : 'Restored as a draft')
      if (row.app) void queryClient.invalidateQueries({ queryKey: ['data-apps'] })
      return refresh()
    },
    onError: fail,
  })
  const copyLink = (row: ArtifactRowData) => {
    let href: string
    const link = row.share_url || row.url
    try {
      href = link ? new URL(link, window.location.origin).toString() : ''
    } catch {
      href = ''
    }
    if (!href) return toast.error('No link to copy')
    void copyTitledLink(href, row.title, { copied: 'Link copied' })
  }

  const scopeKey = JSON.stringify([query, selectionOf(search), search.status, place])
  useEffect(() => {
    setChecked(new Set())
  }, [scopeKey])
  const [reveal, setReveal] = useState({ key: scopeKey, count: RENDER_STEP })
  const [expanded, setExpanded] = useState<string | null>(null)
  useEffect(() => {
    setExpanded(null)
    setReveal({ key: scopeKey, count: RENDER_STEP })
  }, [scopeKey])
  const searchMode =
    list.isPlaceholderData || isLibrary ? null : (list.data?.pages[0]?.search_mode ?? null)
  const searchCollapsed = collapsesSearch(
    searchMode !== null,
    expanded === scopeKey,
    appRows.length,
  )
  const shownCount = searchCollapsed
    ? SEARCH_VISIBLE
    : reveal.key === scopeKey
      ? reveal.count
      : RENDER_STEP
  useEffect(() => {
    if (search.sel) {
      lastOpened.current = search.sel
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
  const detailsHref = (row: ArtifactRowData, hash?: string) =>
    row.app
      ? (appSettingsInAgnesHref(row.app, appsInAgnes, hash) ??
        `${appDetailsHref(row.app)}?return=${encodeURIComponent(searchHref({ ...search, sel: undefined }))}${hash ? `#${hash}` : ''}`)
      : `/artifacts/${encodeURIComponent(row.id)}?return=${encodeURIComponent(
          searchHref({ ...search, sel: undefined }),
        )}${hash ? `#${hash}` : ''}`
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
        if (action === 'draft') return api.patch(row.id, { status: action })
        if (action === 'watch') return api.watch(row.id)
        if (action === 'tag' && row.app)
          return appsClient.setLabels(row.app.slug, { add: [tag ?? ''] })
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
    onSuccess: ({ done, noChannel, skipped, failed }, { action, tag, targets }) => {
      const appsSkipped = targets.filter((row) => row.app && !bulkEligible(action, row)).length
      const pagesSkipped = skipped - appsSkipped
      const [first, ...rest] = noChannel
      if (first) {
        setPendingWatches(rest)
        setWatchTarget({
          id: first.id,
          title: first.title || 'Untitled artifact',
          canManage: noChannel.every((row) => row.capabilities?.edit === true),
        })
        setWatchDialogOpen(true)
        if (done.length === 0 && failed === 0) return refresh()
      }
      const what = {
        final: 'Marked as final',
        draft: 'Reopened as draft',
        watch: 'Watching',
        tag: `Labelled “${tag ?? ''}”`,
        trash: 'Moved to trash',
        restore: pluralWord(done.length, 'Restored as a draft', 'Restored as drafts'),
      }[action]
      const notes = [
        pagesSkipped > 0
          ? `${pluralize(pagesSkipped, itemNoun)} left as ${pluralWord(pagesSkipped, 'it was', 'they were')}: already done, or you cannot change ${pluralWord(pagesSkipped, 'it', 'them')}`
          : '',
        appsSkipped > 0
          ? `${pluralize(appsSkipped, 'app')} left as ${pluralWord(appsSkipped, 'it was', 'they were')}: apps can't be ${APP_BULK_WORDS[action]} yet`
          : '',
        failed > 0 ? `${pluralize(failed, 'artifact')} failed` : '',
      ].filter(Boolean)
      if (action === 'trash' && done.length > 0)
        notes.push('Restoring them later makes them drafts again')
      toast.success(
        `${what}: ${pluralize(done.length, done.some((row) => row.app) ? 'item' : itemNoun)}`,
        {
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
                            `${pluralWord(back, 'Restored as a draft', 'Restored as drafts')}: ${pluralize(back, 'artifact')}`,
                            {
                              description:
                                lost > 0
                                  ? `${pluralize(lost, 'artifact')} could not be restored`
                                  : undefined,
                            },
                          )
                        else toast.error('Nothing could be restored. Try again from the trash.')
                      })
                      .then(refresh)
                  },
                }
              : undefined,
        },
      )
      const doneIds = new Set(done.map((row) => row.id))
      if (done.length > 0)
        setChecked((prev) => new Set([...prev].filter((id) => !doneIds.has(id) && failed > 0)))
      if (action === 'tag') void queryClient.invalidateQueries({ queryKey: ['data-apps'] })
      return refresh()
    },
    onError: fail,
  })
  const selectable = searchCollapsed ? collapsedRows(rows) : rows
  const checkedRows = selectable.filter((row) => checked.has(row.id))
  const visibleKey = selectable.map((row) => row.id).join('|')
  useEffect(() => {
    const visible = new Set(visibleKey.split('|'))
    setChecked((prev) => {
      const next = [...prev].filter((id) => visible.has(id))
      return next.length === prev.size ? prev : new Set(next)
    })
  }, [visibleKey])
  const appsChecked = checkedRows.filter((row) => row.app).length
  const canBulk = (action: BulkAction) => checkedRows.some((row) => bulkEligible(action, row))
  const bulkReason = (action: BulkAction) =>
    canBulk(action) ? undefined : `None of the selected items can be ${BULK_DONE[action]}.`
  const anyEditable = checkedRows.some((row) => row.capabilities?.edit === true)
  const statusEditable = statusOn && anyEditable
  const runBulk = (action: BulkAction, tag?: string) => {
    if (action === 'final') {
      const eligible = checkedRows.filter((row) => bulkEligible('final', row))
      finalSkipped.current = checkedRows.length - eligible.length
      if (eligible.length > 0) markFinal.open(eligible.map(finalTarget))
      return
    }
    if (!bulk.isPending && checkedRows.length > 0)
      bulk.mutate({ action, targets: checkedRows, tag })
  }

  const myCopies = useMyWorkingCopies(
    client,
    !isLibrary && instanceSettings?.web_editor === true,
    true,
  )
  const unpublished = useMemo(() => unpublishedArtifactIds(myCopies.data?.pages), [myCopies.data])
  const ordered = spacesFirst
    ? [...rows.filter((row) => row.is_space), ...rows.filter((row) => !row.is_space)]
    : rows
  const drawn = ordered.slice(0, shownCount)
  const thumbsOn = shownLayout === 'grid' && instanceSettings?.static_previews === true
  const seenCards = useSeenCards(thumbsOn)
  const refreshList = () => void queryClient.invalidateQueries({ queryKey: KEYS.list(query) })
  const thumbFor = useThumbs(
    client,
    JSON.stringify(KEYS.list(query)),
    list.data?.pages.map((page) =>
      page.data.filter((row) => !(row.is_space && isScreenshot(row))),
    ) ?? [],
    GRID_CARD_WIDTH,
    thumbsOn,
    refreshList,
    seenCards,
  )
  const ctx: RowContext = {
    appOpenHref: (row) => (row.app ? appOpenHref(row.app, appsInAgnes) : null),
    me,
    thumbFor,
    activeTags: selectedTags,
    activeTopics: splitValues(search.topic),
    onTopic:
      instanceSettings?.web_editor !== true
        ? undefined
        : (topic) => {
            const current = splitValues(search.topic)
            const next = current.includes(topic)
              ? current.filter((t) => t !== topic)
              : [...current, topic]
            patch({ topic: joinValues(next) })
          },
    unpublished,
    cardDate: sortOf(search) === 'created' ? 'created' : 'edited',
    searchMode: searchMode !== null,
    pageLinks: searchMode !== null && instanceSettings?.space_reader_enabled === true,
    show: (property) =>
      shows(
        display,
        property,
        lookNext ? shownLayout : 'list',
        instanceSettings?.web_editor === true,
      ),
    checked,
    onCheck: (row, on) =>
      setChecked((prev) => {
        const next = new Set(prev)
        if (on) next.add(row.id)
        else next.delete(row.id)
        return next
      }),
    detailsHref,
    currentSpace: search.space,
    watchPendingId: watch.isPending ? (watch.variables?.id ?? null) : null,
    onWatch: (row) => {
      if (!watch.isPending) watch.mutate(row)
    },
    onCopyLink: copyLink,
    onSetStatus: (row, status) => {
      if (status === 'final') return markFinal.open([finalTarget(row)])
      if (!setStatus.isPending) setStatus.mutate({ row, status })
    },
    onTrash: (row) => {
      if (!trash.isPending) trash.mutate(row)
    },
    onRestore: (row) => {
      if (!restore.isPending) restore.mutate(row)
    },
    viewer,
    onShare: setShareTarget,
    onQuickLook: viewer ? (row) => setQuickLookId(row.id) : undefined,
    canWebEdit: (row) =>
      instanceSettings?.web_editor === true &&
      !isLibrary &&
      !row.app &&
      row.capabilities?.edit === true &&
      row.status !== 'final' &&
      row.status !== 'trashed' &&
      Boolean(row.head_version),
    onWebEdit: (row) => {
      const href = detailsHref(row)
      window.location.assign(`${href}${href.includes('?') ? '&' : '?'}edit=1`)
    },
    modifierOpen: instanceSettings?.web_editor === true && !isLibrary,
    look: lookNext,
    kinds,
    onAddToSpace: canAddToSpace ? (rows) => setSpacing(rows) : undefined,
  }

  const askToMake = canChat ? <AskAgnesButton prompt="Make me a weekly revenue report" /> : null
  const seeAll = (
    <Button type="button" variant="secondary" size="small" onClick={() => onSearch({})}>
      See all I can see
    </Button>
  )
  const emptyState = (): {
    title?: string
    message: ReactNode
    action?: ReactNode
    icon?: ReactNode
  } => {
    if (activeView && shownActive && !search.q && sameSearch(search, shownActive.search))
      return {
        title: `Nothing in “${activeView.name}” right now`,
        message: 'Its filters match no artifacts you can open.',
      }
    if (place === 'trash')
      return {
        title: 'Trash is empty',
        icon: <Trash2Icon aria-hidden />,
        message: 'Artifacts you move to trash wait here until you restore them.',
      }
    if (place === 'watching')
      return {
        title: 'You’re not watching anything yet',
        icon: <EyeIcon aria-hidden />,
        message: 'Select the eye on an artifact to hear about its new versions and comments.',
        action: seeAll,
      }
    if (place === 'shared')
      return truncated
        ? {
            message: `None of the first ${loaded.length} artifacts shared with you were sent to you or your groups. Looking through the rest…`,
          }
        : {
            title: 'Nothing sent to you yet',
            message:
              'When someone shares an artifact with you or your groups, it lands here. Artifacts everyone can open are in All.',
            action: seeAll,
          }
    if (place === 'mine')
      return {
        title: 'You haven’t made any artifacts yet',
        message: 'Reports, decks and other artifacts you or your agents publish land here.',
        action: (
          <>
            <NewReportButton />
            <NewArtifactButton />
            {instanceSettings?.space_reader_enabled && !isLibrary && (
              <Button variant="secondary" onClick={openNewSpaceDialog}>
                New space
              </Button>
            )}
            {askToMake}
          </>
        ),
      }
    if (place === 'instance')
      return {
        title: 'No artifacts on this instance yet',
        message: 'Once people publish reports, decks or apps, every one of them shows up here.',
      }
    return {
      title: 'No artifacts yet',
      message:
        apps.data?.enabled === true
          ? 'Pages are what people read, comment on and present; apps are tools people use. Both show up here.'
          : 'An artifact is a document or page you or your assistant publish at a stable link, for others to read, comment on and build on.',
      action: (
        <>
          <NewReportButton />
          <NewArtifactButton />
          {instanceSettings?.space_reader_enabled && !isLibrary && (
            <Button variant="secondary" onClick={openNewSpaceDialog}>
              New space
            </Button>
          )}
          {askToMake}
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
    ) : refused ? (
      <>
        {readableError(listError)}
        {superAdminNames && ` Ask a super admin: ${superAdminNames}.`}
      </>
    ) : (
      <>
        The artifact list could not be loaded.{' '}
        <ButtonInline
          onClick={() => {
            if (appsPlace && apps.isError) void apps.refetch()
            if (trashAppsFailed) void trashedApps.refetch()
            void refresh()
          }}
        >
          Try again
        </ButtonInline>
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
  const lookable = viewer ? drawn.filter((row) => !row.app && !row.is_space && canPreview(row)) : []
  lookableIds.current = new Set(lookable.map((row) => row.id))
  const lookIndex = quickLookId ? lookable.findIndex((row) => row.id === quickLookId) : -1
  const looking = lookIndex >= 0 ? lookable[lookIndex] : undefined
  const footer =
    searchCollapsed && moreResultsLabel(rows.length) ? (
      <div className="tw:mt-3">
        <LoadMore
          hasMore
          label={moreResultsLabel(rows.length) ?? ''}
          onLoad={() => {
            setReveal({ key: scopeKey, count: expandedCount(rows.length, RENDER_STEP) })
            setExpanded(scopeKey)
          }}
        />
      </div>
    ) : rows.length > drawn.length ? (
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

  const searchElsewhere = () => {
    const term = search.q?.trim()
    if (!term) return undefined
    const widest: Place = isAdmin ? 'instance' : 'all'
    const scoped =
      Boolean(search.space || activeView) ||
      (place !== widest && place !== 'trash' && place !== 'systems' && place !== 'recent')
    if (!scoped && !canChat) return undefined
    return (
      <>
        {scoped && (
          <Button
            type="button"
            variant="secondary"
            size="small"
            onClick={() =>
              leaveDraft(() => {
                setEditor(null)
                leaveView()
                onSearch({ ...placeSearch(widest), q: term })
              })
            }
          >
            {widest === 'instance' ? 'Search all on instance' : 'Search all artifacts'}
          </Button>
        )}
        {canChat && (
          <Button type="button" variant="invisible" size="small" onClick={() => askAgnes(term)}>
            <Sparkles aria-hidden size={14} />
            Ask {brand.full}
          </Button>
        )}
      </>
    )
  }

  const body = () => {
    const ready = failed ? 'failed' : loading ? 'loading' : 'ready'
    if (ready === 'ready' && total === 0 && showExamples && !truncated)
      return (
        <ArtifactExamples
          narrow={narrow}
          apps={apps.data?.enabled === true}
          guide={guide}
          onGuideNeeded={() => setGuideRequested(true)}
          note={place === 'all' ? undefined : EXAMPLES_NOTES[place]}
          origin={instanceSettings?.origin}
        />
      )
    if (ready === 'ready' && total === 0) {
      const viewEmpty =
        activeView && shownActive && !search.q && sameSearch(search, shownActive.search)
      if (search.space && !search.q && appliedCount(selection) <= 1)
        return (
          <div className="index-state">
            <StateView
              state="empty"
              size="page"
              title={spaceTitle ? `Nothing in ${spaceTitle} yet` : 'Nothing in this space yet'}
              message="Artifacts added to this space show up here."
            />
          </div>
        )
      if (filtered && !viewEmpty)
        return (
          <div className="index-state">
            <NothingFound
              term={search.q}
              filtered={appliedCount(selection) > 0}
              where={
                truncated
                  ? `among the first ${loaded.length} in ${spaceTitle ?? placeTitle}`
                  : `in ${spaceTitle ?? placeTitle}`
              }
              tail={
                truncated
                  ? autoLoad
                    ? 'Looking through the rest…'
                    : 'Load more to look further.'
                  : undefined
              }
              relax={
                bestRelax
                  ? {
                      label: bestRelax.label,
                      total: bestRelax.total,
                      onRelax: () => onSearch(bestRelax.next),
                    }
                  : undefined
              }
              onClear={() => onSearch(clearFilters(search))}
              more={searchElsewhere()}
            />
            {loadMore}
          </div>
        )
      const { title, message, action, icon } = emptyState()
      return (
        <div className="index-state">
          <StateView
            state="empty"
            size="page"
            title={title}
            message={message}
            action={action}
            icon={icon}
          />
          {loadMore}
        </div>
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
    }).filter(
      (col) =>
        !(docked && (col.id === 'made_by' || col.id === 'status')) &&
        !(!statusColumn && col.id === 'status'),
    )
    return (
      <IndexBody<ArtifactRowData>
        columns={tableColumns}
        rows={drawn}
        rowKey={(r) => r.id}
        state={ready}
        messages={messages}
        view={narrow || shownLayout === 'grid' ? 'cards' : 'table'}
        cardsClassName={lookNext && shownLayout === 'grid' ? 'artifact-cards' : undefined}
        tableExtraClassName={lookNext ? 'data-table--fixed' : undefined}
        card={(row) => (
          <ArtifactCard
            row={row}
            ctx={ctx}
            preview={
              shownLayout !== 'grid' ? undefined : row.app ? (
                <AppPreview row={row} />
              ) : (
                <ArtifactPreview
                  row={row}
                  api={api}
                  staticOnly={instanceSettings?.static_previews === true}
                  thumb={thumbFor(row.id)}
                />
              )
            }
          />
        )}
        onRowModifiedActivate={(row, event) => {
          openByModifier(row, ctx, event)
        }}
        onRowActivate={(row) => {
          if (checked.size > 0) return toggleCheck(row, ctx)
          const inAgnes = row.app ? appOpenHref(row.app, appsInAgnes) : null
          if (inAgnes) {
            rememberScroll()
            window.location.assign(inAgnes)
            return
          }
          const url =
            viewer && !row.app
              ? null
              : readerUrl(
                  row,
                  searchMode !== null && instanceSettings?.space_reader_enabled === true,
                )
          if (url) window.open(url, '_blank', 'noopener,noreferrer')
          else {
            rememberScroll()
            window.location.assign(detailsHref(row))
          }
        }}
        footer={footer}
        groups={
          groupRows(
            drawn,
            display.group,
            me,
            [...selectedTags, ...tags.map((t) => t.tag)],
            undefined,
            lookNext,
          ) ?? (lookNext && spacesFirst ? spaceGroups(drawn) : undefined)
        }
      />
    )
  }

  const leaveDraft = (go: () => void) =>
    editor && viewDraftDirty ? setPendingLeave(() => go) : go()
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
        ? pluralize(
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
    savedViews.update(activeView.id, keepingHiddenStatus({ search, display }, activeView, statusOn))
    clearDraft(activeView.id)
    onSearch({ ...search, v: activeView.id })
    toast.success(`Updated the view “${activeView.name}”`)
  }
  const resetActiveView = () => {
    if (!activeView) return
    clearDraft(activeView.id)
    onSearch({ ...activeView.search, v: activeView.id, q: search.q, sel: search.sel })
  }
  const openPlace = (target: Place) =>
    leaveDraft(() => {
      setEditor(null)
      leaveView()
      onSearch(placeSearch(target))
    })
  const viewTabs = (
    <ArtifactViewTabs
      places={tabPlaces}
      counts={placeCounts}
      utilities={
        isRecent
          ? []
          : lookNext
            ? (['systems', 'trash'] as const).filter((target) => target === place)
            : ['systems', 'trash']
      }
      activePlace={place}
      activeViewId={activeView?.id ?? null}
      views={savedViews.views}
      hrefFor={(target) =>
        target === 'all' ? ALL_ARTIFACTS_HREF : searchHref(placeSearch(target))
      }
      viewHref={(view) => searchHref({ ...view.search, v: view.id })}
      onPlace={openPlace}
      onView={(view) => leaveDraft(() => openView(view))}
      onNew={
        isLibrary || isRecent || place === 'trash' || nothingAtAll
          ? undefined
          : () => setEditor({ mode: 'create' })
      }
      newDisabled={lookNext && (isLibrary || place === 'trash')}
      changedIds={changedIds}
      compact={docked || lookNext}
      narrow={narrow}
      onEdit={(view) => setEditor({ mode: 'edit', view })}
    />
  )
  const filterButton = (trigger: 'filter' | 'add' | 'icon' = narrow ? 'icon' : 'filter') => (
    <FacetFilter
      label="Filter artifacts"
      facets={facets}
      rows={filterRows}
      selection={selection}
      onChange={setSelection}
      menu={menu}
      counts
      loading={filterOptionsLoading}
      onOptionsRetry={retryFilterOptions}
      trigger={trigger}
    />
  )
  const displayMenu = (compact: boolean) => (
    <ArtifactDisplayMenu
      prefs={display}
      layout={shownLayout}
      onLayout={narrow ? undefined : setLayout}
      search={search}
      compact={compact}
      kinds={appsMerged}
      cards={lookNext}
      cardTags={instanceSettings?.web_editor === true}
      statuses={statusOn}
      statusField={statusColumn}
      onChange={setDisplay}
      onPatch={patch}
    />
  )
  const ShownViewBar = lookNext ? ViewBar : ClassicViewBar
  const headerSearchBox = !lookNext ? null : isLibrary ? (
    <SearchBox
      key="systems"
      q={search.q}
      label="Search systems"
      placeholder={narrow ? 'Search' : 'Search systems'}
      inputRef={searchRef}
      onCommit={commitQuery}
    />
  ) : isRecent ? (
    recent.search
  ) : !nothingAtAll ? (
    <SearchBox
      key="artifacts"
      q={search.q}
      label="Find artifacts"
      placeholder="Find artifacts"
      inputRef={searchRef}
      onCommit={editor ? commitQuery : commitSearch}
    />
  ) : null
  const asks = !isLibrary && !isRecent && !editor
  const headerSearch = headerSearchBox ? (
    <AskSearchField
      ready={asks && askState.ready}
      onKeyDownCapture={asks ? askState.onKeyDownCapture : () => undefined}
    >
      <div className="fbar__search page-search" role="search">
        {headerSearchBox}
      </div>
    </AskSearchField>
  ) : null
  const headerMenu: OverflowMenuItem[] = [
    ...(headerSearch
      ? [{ label: 'My watches', onSelect: () => router?.history.push(WATCHES_PATH) }]
      : []),
    ...(headerSearch && importOn && !isLibrary
      ? [{ label: 'Import knowledge', onSelect: () => setImportOpen(true) }]
      : []),
    ...(['systems', 'trash'] as const).map((target) => ({
      label: PLACE_TITLES[target],
      onSelect: () => openPlace(target),
    })),
  ]
  const viewActions = {
    open: !isLibrary && !isRecent && place !== 'trash' && viewChanged && !editor,
    onSaveAs: () => setEditor({ mode: 'create' }),
    onSave: activeView ? saveActiveView : undefined,
    onReset: activeView ? resetActiveView : undefined,
  }

  const systemOpen = isLibrary && Boolean(search.sel)
  const contentSystemOpen = systemOpen && selectedSystem?.kind === 'content'
  const designSystemOpen = systemOpen && selectedSystem?.kind === 'design'
  const drawerOpen = systemOpen
  const drawerLabel = designSystemOpen
    ? 'Design system'
    : contentSystemOpen
      ? selectedContentSystem?.content_kind === 'style'
        ? 'Writing style'
        : 'Document type'
      : 'System'
  const renderDrawer = (inSheet: boolean) =>
    selectedDesignSystem ? (
      <DesignSystemDetails
        key={selectedDesignSystem.id}
        row={selectedDesignSystem}
        inSheet={inSheet}
        onClose={() => patch({ sel: undefined })}
        onUse={(row) => openNewArtifactWith({ designSystem: `${row.id}@${row.head_version}` })}
      />
    ) : selectedContentSystem ? (
      <ContentSystemDetails
        key={selectedContentSystem.ref}
        row={selectedContentSystem}
        known={allContentSystems}
        api={api}
        inSheet={inSheet}
        onClose={() => patch({ sel: undefined })}
        onSelect={(row) => patch({ sel: contentSystemSel(row) })}
        onUse={useContentSystem}
      />
    ) : systemOpen ? (
      !libraryLoaded ? (
        <StateView state="loading" message="Loading details…" />
      ) : linkedDesignSystem.isError &&
        !(
          linkedDesignSystem.error instanceof ApiError && linkedDesignSystem.error.status === 404
        ) ? (
        <StateView
          state="failed"
          message="The design system could not be loaded."
          action={
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => void linkedDesignSystem.refetch()}
            >
              Try again
            </Button>
          }
        />
      ) : (
        <StateView
          state="not_found"
          message="This system is not in the list you can see."
          action={
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => patch({ sel: undefined })}
            >
              Close
            </Button>
          }
        />
      )
    ) : null

  const nextBulkBar =
    checkedRows.length > 0 && !isLibrary ? (
      <div className="bulk-bar">
        <div
          ref={bulkRef}
          role="region"
          aria-label="Selected artifacts"
          className="bulk-bar__card tw:flex-wrap"
          style={{ maxWidth: 'calc(100% - 32px)' }}
        >
          <span className="bulk-bar__count tw:text-sm" aria-live="polite">
            {checkedRows.length} selected
          </span>
          <span className="bulk-bar__actions tw:items-center">
            {place !== 'trash' && (
              <>
                {statusEditable && (
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    disabled={bulk.isPending}
                    disabledReason={bulkReason('final')}
                    onClick={() => runBulk('final')}
                  >
                    Mark as final
                  </Button>
                )}
                {statusEditable && (
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    disabled={bulk.isPending}
                    disabledReason={bulkReason('draft')}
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
                    <Button
                      type="button"
                      variant="secondary"
                      size="small"
                      disabled={bulk.isPending}
                      disabledReason={bulkReason('tag')}
                    >
                      Add my label…
                    </Button>
                  }
                />
                <Button
                  type="button"
                  variant="secondary"
                  size="small"
                  disabled={bulk.isPending}
                  disabledReason={bulkReason('watch')}
                  onClick={() => runBulk('watch')}
                >
                  Watch
                </Button>
                {canAddToSpace && (
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    disabled={
                      bulk.isPending ||
                      !checkedRows.some((row) => !row.app && row.status !== 'trashed')
                    }
                    disabledReason={
                      checkedRows.some((row) => !row.app && row.status !== 'trashed')
                        ? undefined
                        : 'Apps and artifacts in the trash can’t go in a space.'
                    }
                    onClick={() =>
                      setSpacing(checkedRows.filter((row) => !row.app && row.status !== 'trashed'))
                    }
                  >
                    Add to space…
                  </Button>
                )}
                {anyEditable && (
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    disabled={bulk.isPending}
                    disabledReason={bulkReason('trash')}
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
                variant="secondary"
                size="small"
                disabled={bulk.isPending}
                disabledReason={bulkReason('restore')}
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
          {appsChecked > 0 && (
            <span className="tw:text-sm" style={{ color: T.textSecondary }}>
              {appsSelectionNote(checkedRows, appsChecked)}
            </span>
          )}
        </div>
      </div>
    ) : null

  const classicBulkBar =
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
              {statusEditable && (
                <Button
                  type="button"
                  variant="secondary"
                  size="small"
                  disabled={bulk.isPending}
                  disabledReason={bulkReason('final')}
                  onClick={() => runBulk('final')}
                >
                  Mark as final
                </Button>
              )}
              {statusEditable && (
                <Button
                  type="button"
                  variant="secondary"
                  size="small"
                  disabled={bulk.isPending}
                  disabledReason={bulkReason('draft')}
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
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    disabled={bulk.isPending}
                    disabledReason={bulkReason('tag')}
                  >
                    Add my label…
                  </Button>
                }
              />
              <Button
                type="button"
                variant="secondary"
                size="small"
                disabled={bulk.isPending}
                disabledReason={bulkReason('watch')}
                onClick={() => runBulk('watch')}
              >
                Watch
              </Button>
              {anyEditable && (
                <Button
                  type="button"
                  variant="secondary"
                  size="small"
                  disabled={bulk.isPending}
                  disabledReason={bulkReason('trash')}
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
              variant="secondary"
              size="small"
              disabled={bulk.isPending}
              disabledReason={bulkReason('restore')}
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
        {appsChecked > 0 && (
          <span className="tw:text-sm" style={{ color: T.textSecondary }}>
            {appsSelectionNote(checkedRows, appsChecked)}
          </span>
        )}
      </div>
    ) : null

  const bulkBar = isRecent ? null : lookNext ? nextBulkBar : classicBulkBar

  const watchesButton = (
    <Button asChild variant="secondary">
      <AppLink href={WATCHES_PATH} title="Opens your watches and notification channels">
        <EyeIcon aria-hidden size={16} />
        {narrow && !lookNext ? 'Watches' : 'My watches'}
        <ArrowUpRight aria-hidden size={14} />
      </AppLink>
    </Button>
  )
  const examplesBusy = importExamples.isPending || importWorkedExamples.isPending
  const importButton =
    importOn && !isLibrary ? (
      <Button type="button" variant="secondary" onClick={() => setImportOpen(true)}>
        Import knowledge
      </Button>
    ) : null
  const headerSecondary =
    lookNext || !isLibrary
      ? importButton
        ? (
            <>
              {watchesButton}
              {importButton}
            </>
          )
        : watchesButton
      : isAdmin && (
          <DropdownMenu>
            <DropdownMenu.Trigger asChild>
              <Button type="button" variant="secondary" disabled={examplesBusy}>
                {examplesBusy ? 'Adding…' : narrow ? 'Examples' : 'Add examples'}
                <ChevronDown aria-hidden size={16} />
              </Button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Content align="end">
              <DropdownMenu.Item
                disabled={!offerStarters}
                title={
                  offerStarters
                    ? 'Ready-made systems such as executive report, technical documentation and academic paper. Adding them leaves the design systems you created untouched.'
                    : 'Every starter design system is already in your list.'
                }
                onSelect={() => importExamples.mutate()}
              >
                {offerStarters && missingExamples > 0
                  ? `Add ${pluralize(missingExamples, 'starter design system')}`
                  : offerStarters
                    ? 'Add the starter design systems'
                    : 'Starter design systems are added'}
              </DropdownMenu.Item>
              <DropdownMenu.Item
                title="Publishes one example artifact per document type and a showcase of the writing styles. Examples someone changed are left alone."
                onSelect={() => importWorkedExamples.mutate()}
              >
                Add worked examples
              </DropdownMenu.Item>
            </DropdownMenu.Content>
          </DropdownMenu>
        )

  const exampleItems =
    lookNext && isAdmin && !examplesBusy
      ? [
          ...(offerStarters
            ? [
                {
                  label:
                    missingExamples > 0
                      ? `Add ${pluralize(missingExamples, 'starter design system')}`
                      : 'Add the starter design systems',
                  hint: 'Ready-made systems such as executive report and technical documentation.',
                  group: 'Examples',
                  onClick: () => importExamples.mutate(),
                },
              ]
            : []),
          {
            label: 'Add worked examples',
            hint: 'One example artifact per document type and a writing-style showcase.',
            group: 'Examples',
            onClick: () => importWorkedExamples.mutate(),
          },
        ]
      : []
  const headerPrimary = isLibrary ? (
    <PrimaryActionButton
      action={{
        label: lookNext && examplesBusy ? 'Adding…' : 'New',
        menu: [
          { label: 'New design system', onClick: openNewDesignSystem },
          { label: 'Add content system', onClick: () => setAddContentSystemOpen(true) },
          ...exampleItems,
        ],
      }}
    />
  ) : (
    !nothingAtAll &&
    (lookNext || !editor) && (
      <PrimaryActionButton
        action={{
          label: 'New',
          menu: [
            ...(instanceSettings?.space_reader_enabled && !isLibrary
              ? [
                  {
                    label: 'New space',
                    onClick: openNewSpaceDialog,
                  },
                ]
              : []),
            ...(!lookNext && !appsMerged
              ? [
                  { label: 'New artifact', onClick: openNewArtifactDialog },
                  { label: 'New report', href: NEW_REPORT_PATH },
                ]
              : [
                  {
                    label: 'New report',
                    href: NEW_REPORT_PATH,
                    hint: 'Opens a chat that drafts a report page with you.',
                  },
                  {
                    label: 'New artifact',
                    onClick: openNewArtifactDialog,
                    hint: KIND_HINTS[PAGE],
                  },
                ]),
            ...(instanceSettings?.sheets === true
              ? [
                  {
                    label: 'New sheet',
                    onClick: openNewSheetDialog,
                    hint: 'A spreadsheet with formulas, empty or from an .xlsx file.',
                  },
                ]
              : []),
            ...(appsMerged && apps.data?.enabled
              ? [
                  {
                    label: 'New app',
                    onClick: () => setCreatingApp('hosted' as const),
                    hint: newAppHint(brand.full),
                  },
                  {
                    label: 'Link an app',
                    onClick: () => setCreatingApp('linked' as const),
                    hint: LINK_APP_HINT,
                  },
                ]
              : []),
          ],
        }}
      />
    )
  )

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
            maxWidth: docked
              ? `calc(var(--width-page) + ${DRAWER_WIDTH + 32}px)`
              : 'var(--width-page)',
            marginInline: 'auto',
            columnGap: 32,
            rowGap: 16,
            marginBottom: docked ? 'calc(-1 * var(--space-10))' : undefined,
          }}
        >
          <div className="tw:min-w-0">
            <PageHeader
              title={spaceTitle ?? 'Artifacts'}
              count={
                isLibrary
                  ? !lookNext || designSystems.isPending || contentSystems.isPending
                    ? undefined
                    : designSystemRows.length + contentSystemRows.length
                  : isRecent
                    ? recent.count
                    : settled && !failed
                      ? headingCount
                      : undefined
              }
              help={
                isLibrary ? (
                  <SystemsExplainerButton />
                ) : (
                  <ArtifactExamplesButton
                    narrow={narrow}
                    apps={apps.data?.enabled === true}
                    guide={guide}
                    onGuideNeeded={() => setGuideRequested(true)}
                    origin={instanceSettings?.origin}
                  />
                )
              }
              subtitle={
                headerSearch && !activeView?.description && !spaceTitle ? undefined : (
                  <span
                    className="tw:line-clamp-2 tw:wrap-anywhere"
                    title={activeView?.description}
                  >
                    {spaceTitle ? 'Artifacts in this space you can open.' : placeLede}
                  </span>
                )
              }
              secondaryAction={headerSearch ?? headerSecondary}
              primaryAction={headerPrimary}
              menu={lookNext ? headerMenu : undefined}
              menuLabel="More artifact places"
            />
            {lookNext ? (
              <>
                <div
                  ref={toolbarRef}
                  className="fbar fbar--ranked"
                  role="group"
                  aria-label={
                    isLibrary ? 'Find systems' : isRecent ? 'Find in history' : 'Find artifacts'
                  }
                  style={docked ? { flexWrap: 'wrap' } : undefined}
                >
                  {viewTabs}
                  {isLibrary ? (
                    <>
                      <span className="fbar__grow" aria-hidden />
                      <FacetFilter
                        label="Filter artifacts"
                        facets={[]}
                        rows={[]}
                        selection={{}}
                        onChange={() => undefined}
                        trigger={narrow ? 'icon' : 'filter'}
                        disabled
                      />
                      <DisplayMenu compact disabled />
                    </>
                  ) : isRecent ? (
                    <>
                      <span className="fbar__grow" aria-hidden />
                      {recent.actions}
                    </>
                  ) : nothingAtAll ? null : (
                    <>
                      <span className="fbar__grow" aria-hidden />
                      {instanceSettings?.web_editor && (
                        <WorkingCopiesSection client={client} compact />
                      )}
                      {filterButton()}
                      {displayMenu(true)}
                    </>
                  )}
                </div>
              </>
            ) : (
              <>
                {viewTabs}
                {isLibrary ? (
                  <div className="fbar fbar--ranked" role="group" aria-label="Find systems">
                    <div className="fbar__search" role="search">
                      <SearchBox
                        q={search.q}
                        label="Search systems"
                        placeholder="Search systems"
                        inputRef={searchRef}
                        onCommit={commitSearch}
                      />
                    </div>
                  </div>
                ) : isRecent ? (
                  !editor && (
                    <div className="fbar fbar--ranked" role="group" aria-label="Find in history">
                      {recent.toolbar}
                    </div>
                  )
                ) : (
                  !nothingAtAll &&
                  !editor && (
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
                      {displayMenu(docked || narrow)}
                    </div>
                  )
                )}
              </>
            )}
            {!headerSearch && !isLibrary && !isRecent && instanceSettings?.web_editor && (
              <WorkingCopiesSection client={client} />
            )}
            {isLibrary && (
              <SystemsList
                design={designSystemRows}
                content={contentSystemRows}
                designQuery={designSystems}
                contentQuery={contentSystems}
                searching={Boolean(search.q)}
                canAddStarters={offerStarters}
                selected={selectedSystem}
                onSelect={(item) => patch({ sel: systemSel(item) })}
                onNewDesignSystem={openNewDesignSystem}
                onClearSearch={() => onSearch(placeSearch('systems'))}
              />
            )}
            {!isLibrary && !isRecent && !nothingAtAll && (
              <>
                {lookNext && !editor && askState.ready && askState.intent && (
                  <AskSearchHint
                    intent={askState.intent}
                    vocabulary={ask.vocabulary}
                    onApply={askState.run}
                  />
                )}
                {unknownView && (
                  <p className="tw:mb-2 tw:text-sm" style={{ color: T.textSecondary }}>
                    This link comes from a saved view that is not in this browser, so you see its
                    filters only. Save it as a view to keep it.
                  </p>
                )}
                <ShownViewBar
                  onDirtyChange={setViewDraftDirty}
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
                  filter={
                    lookNext ? (
                      appliedCount(selection) > 0 ? null : (
                        <span className="tw:text-sm" style={{ color: T.textMuted }}>
                          No filters yet. Use Filter to add some.
                        </span>
                      )
                    ) : (
                      filterButton('add')
                    )
                  }
                  tools={lookNext ? null : displayMenu(true)}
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
                      ...keepingHiddenStatus({ search, display }, editor.view, statusOn),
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
                <ConfirmAction
                  open={pendingLeave !== null}
                  title="Discard your changes to this view?"
                  body="The name and description you typed are lost."
                  confirmLabel="Discard"
                  cancelLabel="Keep editing"
                  busy={false}
                  onCancel={() => setPendingLeave(null)}
                  onConfirm={() => {
                    const go = pendingLeave
                    setPendingLeave(null)
                    go?.()
                  }}
                />
              </>
            )}
            {needsChannel && (
              <p className="tw:mb-3 tw:text-sm">
                To watch an artifact, first choose where notifications go on your{' '}
                <AppLink href={WATCHES_PATH} style={{ color: T.link }}>
                  watches page
                </AppLink>
                .
              </p>
            )}
            {appsHiddenBy.length > 0 && (
              <p className="tw:mb-3 tw:text-sm" style={{ color: T.textSecondary }}>
                Apps aren’t shown: the {listWords(appsHiddenBy)}{' '}
                {pluralWord(appsHiddenBy.length, 'filter only applies', 'filters only apply')} to
                pages.
              </p>
            )}
            {bulkBar}
            {isRecent && recent.view}
            {!isLibrary && !isRecent && (
              <div>
                {searchMode && (
                  <SearchModeBadge mode={searchMode} stats={list.data?.pages[0]?.search_stats} />
                )}
                {body()}
              </div>
            )}
            {nextBulkBar && lookNext && !isRecent && (
              <div
                className="bulk-bar__clearance"
                aria-hidden="true"
                style={{ height: bulkHeight }}
              />
            )}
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
            {importOn && (
              <ImportKnowledgePanel
                client={client}
                open={importOpen}
                onOpenChange={setImportOpen}
                outcome={importOutcome}
              />
            )}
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
        {markFinal.element}
        {watchTarget && (
          <WatchChannelDialog
            open={watchDialogOpen}
            onOpenChange={setWatchDialogOpen}
            client={client}
            artifact={watchTarget}
            quick={viewer}
            agentProfiles={agentProfiles}
            canManage={watchTarget.canManage}
            statusEvents={statusOn}
            onWatched={(channelId, isDefault, events) => {
              setNeedsChannel(false)
              const rest = pendingWatches
              setPendingWatches([])
              if (rest.length > 0)
                void Promise.allSettled(
                  rest.map((row) => watchApi.watch(row.id, channelId, events)),
                ).then((results) => {
                  const lost = results.filter((r) => r.status === 'rejected').length
                  if (lost > 0)
                    toast.error(`${pluralize(lost, 'artifact')} could not be watched`, {
                      description: 'Try watching them again.',
                    })
                  return refresh()
                })
              toast.success('Watching', {
                id: `watch-${watchTarget.id}`,
                description: (
                  <span>
                    {isDefault
                      ? 'Later watches go to the same place.'
                      : 'It is not your default channel, so the next watch asks again. Set one on'}{' '}
                    <AppLink
                      href={WATCHES_PATH}
                      style={{ color: 'inherit', textDecoration: 'underline' }}
                    >
                      My watches
                    </AppLink>
                  </span>
                ),
              })
              return refresh()
            }}
          />
        )}
        {looking && (
          <ArtifactQuickLook
            row={looking}
            api={client}
            me={me}
            pageHref={detailsHref(looking)}
            position={{ index: lookIndex, total: lookable.length }}
            onPrev={
              lookIndex > 0 ? () => setQuickLookId(lookable[lookIndex - 1]?.id ?? null) : undefined
            }
            onNext={
              lookIndex < lookable.length - 1
                ? () => setQuickLookId(lookable[lookIndex + 1]?.id ?? null)
                : undefined
            }
            onClose={() => {
              const id = looking.id
              setQuickLookId(null)
              window.setTimeout(
                () =>
                  document
                    .querySelector<HTMLElement>(`[data-row-title="${CSS.escape(id)}"]`)
                    ?.focus(),
                0,
              )
            }}
          />
        )}
        {shareTarget?.app && (
          <DataAppShareDialog
            api={client}
            app={shareTarget.app}
            linkUrl={
              viewer && canOpenApp(shareTarget.app)
                ? new URL(shareTarget.app.url, window.location.origin).toString()
                : null
            }
            onClose={() => setShareTarget(null)}
            onSaved={() => {
              const slug = shareTarget.app?.slug ?? ''
              setShareTarget(null)
              for (const queryKey of SHARING_QUERY_KEYS(slug)) {
                void queryClient.invalidateQueries({ queryKey })
              }
            }}
          />
        )}
        {shareTarget && !shareTarget.app && (
          <ShareDialog
            api={client}
            request={{
              resourceType: 'artifact',
              resourceId: shareTarget.id,
              title: shareTarget.title || 'Untitled artifact',
              editPeople: true,
            }}
            onClose={() => setShareTarget(null)}
            onDeclinesSeen={() => undefined}
            onSaved={({ leftOut }) => {
              if (!leftOut) setShareTarget(null)
              void refresh()
            }}
          />
        )}
        <NewAppDialog
          api={client}
          kind={creatingApp}
          onClose={() => setCreatingApp(null)}
          onCreated={(slug) => {
            setCreatingApp(null)
            void queryClient.invalidateQueries({ queryKey: ['data-apps'] })
            window.location.assign(`/apps/detail/${encodeURIComponent(slug)}`)
          }}
        />
        {spacing && (
          <AddToSpaceDialog api={client} artifacts={spacing} onDone={() => setSpacing(null)} />
        )}
        {newSpaceOpen && instanceSettings?.space_reader_enabled && (
          <NewSpaceDialog
            client={client}
            onClose={() => {
              setNewSpaceOpen(false)
              window.setTimeout(() => newArtifactOpener.current?.focus(), 0)
            }}
            onCreated={(artifact) => {
              setNewSpaceOpen(false)
              window.location.assign(`/artifacts/${encodeURIComponent(artifact.id)}`)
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
          webEditor={instanceSettings?.web_editor === true}
          preset={newArtifactPreset}
        />
        {instanceSettings?.sheets === true && (
          <NewSheetDialog
            open={newSheetOpen}
            onOpenChange={(next) => {
              setNewSheetOpen(next)
              if (!next) window.setTimeout(() => newArtifactOpener.current?.focus(), 0)
            }}
          />
        )}
      </div>
    </TooltipProvider>
  )
  return (
    <NewArtifactContext.Provider value={openNewArtifactDialog}>{page}</NewArtifactContext.Provider>
  )
}
