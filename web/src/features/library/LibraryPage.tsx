import { inSurface, MULTI_KIND_VIEWS, SURFACE_PATHS, SURFACE_VIEWS } from './state'
import { ALL_LABEL, SLIM_LIBRARY_SUBTITLE, SURFACE_SUBTITLES, SURFACE_TITLES } from './views'
import {
  knowledgeHeader,
  knowledgePath,
  useKnowledge as useKnowledgeSwitch,
} from '../knowledge/tabs'
import { Button } from '@keboola/design'
import { useRouter } from '@tanstack/react-router'
import type { Bootstrap } from '../../bootstrap'
import { knowledgeNav } from '../knowledge/KnowledgeNav'
import { toast } from '../../patterns/toast'
import { copyText } from '../../patterns/useCopy'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  Note,
  useNarrow,
  useSavedViews,
  useViewDrafts,
  type DisplayLayout,
  type IndexDisplay,
  type IndexPageBase,
  type IndexPageProps,
  type IndexPageSingle,
  type IndexViewsModel,
  type KnowledgeMapView,
  type RowSelection,
} from '../../patterns'
import { applyFacets, appliedCount, type FacetSelection } from '../../patterns/facets'
import { CardAction } from './AgentsUseIt'
import { addMenu, newFolderAction, offersUpload, type Dialog } from './addMenu'
import { KEYS, libraryApi, type CreatedCollection } from './api'
import {
  ACTIONS_COLUMN,
  card,
  fieldDefs,
  fieldsShown,
  makeColumns,
  overflowItems,
  TABLE_CLASS,
} from './columns'
import {
  CATALOG_DEFAULT_ORDER,
  CATALOG_ORDERINGS,
  catalogGroups,
  catalogOrder,
  catalogRow,
} from './catalog'
import { DraftsGroup } from './DraftsGroup'
import { destinationEmpty, destinationSubtitle } from './destination'
import { emptyMessage } from './emptyStates'
import { ADMIN_VISIBLE, buildFacets, entrySearchText, matchesTerm } from './facets'
import { useFolderRows } from './FolderRows'
import { libraryAside } from './LibraryDrawer'
import { KnowledgeExplorer, KnowledgeMapCard, useKnowledge } from './KnowledgeMapCard'
import { cappedGroupings } from './allSections'
import { DocumentHits, searchDocuments } from './DocumentHits'
import { graphEntries, isGraphEntry, useGraphMatches } from './graphMatches'
import { LibraryDialogs } from './LibraryDialogs'
import {
  ALL_VIEW,
  DEFAULT_ORDER,
  FIELDS_STORAGE_KEY,
  GROUP_KIND,
  GROUP_NONE,
  FACET_KEY_OF_PARAM,
  groupingsFor,
  inSlice,
  inView,
  isNarrowed,
  joinValues,
  LAYOUT_STORAGE_KEY,
  nextSearch,
  ORDERINGS,
  sameSearch,
  selectionOf,
  sliceOf,
  VIEW_IDS,
  viewSearch,
  withSelection,
  type LibrarySearch,
} from './state'
import {
  entriesOf,
  isFolder,
  isPairTarget,
  sectionInfo,
  type Entry,
  type LibraryDestinationKey,
  type LibraryPage,
  type Surface,
  type ViewId,
} from './types'
import { useLibraryActions } from './useLibraryActions'
import type { IndexAsk } from '../../patterns/AskSearch'
import { ASK_PLACEHOLDERS, askOutcome, askVocabulary, rememberOwners, YOU } from './ask'
import { ownerName } from './display'
import { rowId, useRowDnd } from './useRowDnd'
import {
  defaultDisplay,
  sameDisplay,
  savedConfig,
  viewHref,
  VIEW_LABELS,
  type LibraryDisplay,
} from './views'
import { MissingMemoryNote } from './MissingMemoryNote'
import { pluralWord, pluralize } from '../../patterns/pluralize'

const CONNECT_DISMISS_KEY = 'library-foot'
const MAP_VIEW_KEY = 'library-knowledge-map-view'

const withQuery = (href: string, term: string) =>
  `${href}${href.includes('?') ? '&' : '?'}q=${encodeURIComponent(term)}`
const CATALOG_FACETS: ReadonlySet<string> = new Set([
  'avail',
  'trust',
  'marketplace',
  'owner',
  'tag',
])
const HIGHLIGHT_MS = 6000
const ARRIVE_MS = 2200
const FOCUS_RETURN_MS = 60

function readStored<T>(key: string, parse: (raw: string) => T | undefined, fallback: T): T {
  try {
    const raw = window.localStorage.getItem(key)
    return raw === null ? fallback : (parse(raw) ?? fallback)
  } catch {
    return fallback
  }
}

function writeStored(key: string, value: string) {
  try {
    window.localStorage.setItem(key, value)
  } catch {
    return
  }
}

export interface UseLibraryArgs {
  surface?: Surface
  api: ApiClient
  search: LibrarySearch
  user: { id: string; isAdmin: boolean }
  brand: string
  branded?: boolean
  instanceName: string
  onSearch: (next: (previous: LibrarySearch) => LibrarySearch, options?: { push?: boolean }) => void
  destination?: { key: LibraryDestinationKey; path: string; title: string }
}

export interface LibraryView {
  page: IndexPageProps<Entry>
  overlays: ReactNode
}

const kindGroupKey = (label: string) => `${GROUP_KIND}:${label}`

const DESTINATION_VIEW: Partial<Record<LibraryDestinationKey, ViewId>> = {
  data_packages: 'data',
  memory: 'memory',
}

function definitionsHint(defs: NonNullable<LibraryPage['definitions']>): string {
  const parts = [
    defs.model_count ? pluralize(defs.model_count, 'semantic model') : null,
    pluralize(defs.metric_count ?? 0, 'metric'),
    `${defs.glossary_count_label || defs.glossary_count || 0} glossary ${pluralWord(defs.glossary_count, 'term')}`,
  ].filter(Boolean)
  return parts.join(' · ')
}

const STORAGE_PREFIX: Record<Surface, string> = { library: '', plugins: 'plugins-' }

function historyIndex(): number | null {
  const index = (window.history.state as { __TSR_index?: unknown } | null)?.__TSR_index
  return typeof index === 'number' ? index : null
}

export function useLibraryPage({
  surface = 'library',
  api,
  search,
  user,
  brand,
  instanceName,
  onSearch,
  destination,
}: UseLibraryArgs): LibraryView {
  const client = useMemo(() => libraryApi(api), [api])
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: KEYS.page(destination?.key),
    queryFn: () => client.page(destination?.key),
  })
  const data = query.data
  const actions = useLibraryActions(client, destination?.key)
  const narrow = useNarrow()
  const knowledgeOn = surface === 'library' && !destination && data?.knowledge_map === true
  const knowledge = useKnowledge(api, knowledgeOn, knowledgeOn ? search.entity : undefined)

  const [layout, setLayout] = useState<DisplayLayout>(() =>
    readStored(
      STORAGE_PREFIX[surface] + LAYOUT_STORAGE_KEY,
      (raw) => (raw === 'grid' ? 'grid' : 'list'),
      'list',
    ),
  )
  const [baseFields, setBaseFields] = useState<string[] | null>(() =>
    readStored<string[] | null>(
      STORAGE_PREFIX[surface] + FIELDS_STORAGE_KEY,
      (raw) => {
        const parsed: unknown = JSON.parse(raw)
        return Array.isArray(parsed)
          ? parsed.filter((k): k is string => typeof k === 'string')
          : undefined
      },
      null,
    ),
  )
  const [dialog, setDialogState] = useState<Dialog | null>(null)
  const opener = useRef<HTMLElement | null>(null)
  const setDialog = useCallback((next: Dialog | null) => {
    if (next) {
      const active = document.activeElement
      opener.current =
        document.querySelector<HTMLElement>('[aria-haspopup="menu"][aria-expanded="true"]') ??
        (active instanceof HTMLElement && active !== document.body ? active : null)
    }
    setDialogState(next)
  }, [])
  const openDialog = useCallback((next: Dialog) => setDialog(next), [setDialog])
  const [checked, setChecked] = useState<ReadonlySet<string>>(new Set())
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(new Set())
  const knowledgeSwitch = useKnowledgeSwitch()
  const [highlight, setHighlight] = useState<string | null>(null)
  const [arrived, setArrived] = useState<string | null>(null)
  const arriving = useRef<string | null>(null)
  const [dismissed, setDismissed] = useState(() =>
    readStored(CONNECT_DISMISS_KEY, (raw) => raw === '1', false),
  )
  const [mapView, setMapView] = useState<KnowledgeMapView>(() =>
    readStored<KnowledgeMapView>(MAP_VIEW_KEY, (raw) => (raw === '3d' ? '3d' : '2d'), '2d'),
  )
  const chooseMapView = (next: KnowledgeMapView) => {
    setMapView(next)
    writeStored(MAP_VIEW_KEY, next)
  }

  const sections = useMemo(() => data?.sections ?? [], [data])
  const narrowedPage = surface === 'library' && data?.narrowed === true
  const slim = knowledgeSwitch && surface === 'library' && !destination
  const surfaceViews = slim
    ? SURFACE_VIEWS[surface].filter((id) => id !== 'memory')
    : SURFACE_VIEWS[surface]
  const term = search.q ?? ''
  const selection = useMemo(() => selectionOf(search), [search])

  const everyEntry = useMemo(
    () => sections.flatMap(entriesOf).filter((entry) => inSurface(surface, entry)),
    [sections, surface],
  )
  const showAdminOnly = Boolean(selection.sharing?.includes(ADMIN_VISIBLE))
  const allEntries = useMemo(
    () =>
      showAdminOnly ? everyEntry : everyEntry.filter((e) => e.page.ownership !== 'admin_visible'),
    [everyEntry, showAdminOnly],
  )
  const heldKinds = useMemo(
    () => new Set(VIEW_IDS.filter((id) => allEntries.some((e) => inView(id, e)))),
    [allEntries],
  )
  const askedSlice = sliceOf(search, surface)
  const picked = search.sel ? everyEntry.find((e) => e.key === search.sel) : undefined
  const asked: ViewId | null =
    slim && askedSlice === null && !narrowedPage
      ? picked && inView('files', picked)
        ? 'files'
        : 'data'
      : askedSlice
  const slice: ViewId | null =
    narrowedPage || (asked && data && !slim && !heldKinds.has(asked)) ? null : asked
  const viewEntries = useMemo(
    () => allEntries.filter((entry) => inSlice(slice, entry)),
    [allEntries, slice],
  )
  const entityFacets = data?.entity_facets
  const allFacets = useMemo(
    () => buildFacets(everyEntry, entityFacets ?? []),
    [everyEntry, entityFacets],
  )
  const facetList = useMemo(() => {
    const adminOnly = everyEntry.some(
      (entry) => entry.page.ownership === 'admin_visible' && inSlice(slice, entry),
    )
    const own = buildFacets(viewEntries, entityFacets ?? []).map((f) =>
      f.key === 'sharing' && adminOnly ? { ...f, options: [ADMIN_VISIBLE] } : f,
    )
    const have = new Set(own.map((f) => f.key))
    return [...own, ...allFacets.filter((f) => !have.has(f.key) && selection[f.key])]
  }, [everyEntry, slice, viewEntries, entityFacets, allFacets, selection])
  const visible = useCallback(
    (entry: Entry) =>
      matchesTerm(entry, term) && applyFacets([entry], allFacets, selection).length === 1,
    [term, allFacets, selection],
  )
  const shownEntries = useMemo(() => viewEntries.filter(visible), [viewEntries, visible])
  const narrowed = isNarrowed(search)

  const folders = useMemo(() => allEntries.filter(isFolder), [allEntries])
  const myFolders = useMemo(
    () => folders.filter((f) => f.page.ownership !== 'shared_with_me'),
    [folders],
  )
  const looseFiles = useMemo(() => viewEntries.filter(isPairTarget), [viewEntries])
  const folderRows = useFolderRows({
    client,
    folders: shownEntries,
    initiallyOpen: search.open,
    term,
    formats: selection.format ?? [],
    autoOpen: !narrow && layout === 'list',
  })
  const byKey = useMemo(() => new Map(everyEntry.map((e) => [e.key, e])), [everyEntry])
  const knowledgeFolders = useMemo(
    () =>
      new Map(everyEntry.filter(isFolder).map((e) => [e.id, { name: e.name, slug: e.page.slug }])),
    [everyEntry],
  )
  const lookup = (key: string | undefined) =>
    key === undefined ? undefined : (byKey.get(key) ?? folderRows.childOf(key))

  const mapOpenedAt = useRef<number | null>(null)
  const exploreRef = useRef<(entity: string | null) => void>(() => undefined)
  const change = useCallback(
    (patch: Partial<LibrarySearch>, options?: { push?: boolean }) =>
      onSearch((previous) => {
        const next = { ...previous, ...patch }
        if (patch.sel !== undefined && !('entity' in patch)) next.entity = undefined
        if ('sel' in patch && patch.sel !== previous.sel)
          Object.assign(next, { connected: undefined, connect_error: undefined, retry: undefined })
        return nextSearch(next)
      }, options),
    [onSearch],
  )

  const viewsConfig = useMemo(() => savedConfig(surface), [surface])
  const store = useSavedViews<LibrarySearch, LibraryDisplay>(viewsConfig)
  const effectiveSearch = viewSearch({ ...search, view: slice ?? undefined })
  const drafts = useViewDrafts<LibrarySearch, LibraryDisplay>({
    views: store.views,
    activeId: search.v,
    search: effectiveSearch,
    baseDisplay: { fields: baseFields },
    onBaseDisplay: (next) => {
      setBaseFields(next.fields)
      writeStored(STORAGE_PREFIX[surface] + FIELDS_STORAGE_KEY, JSON.stringify(next.fields))
    },
    viewSearch,
    sameSearch,
    sameDisplay,
    defaultChanged: (s, d) =>
      appliedCount(selectionOf(s)) > 0 ||
      s.group !== undefined ||
      s.order !== undefined ||
      !sameDisplay(d, defaultDisplay()),
  })
  const activeSaved = drafts.activeView
  const savedHere = store.views.filter(
    (v) => v.search.view === undefined || surfaceViews.includes(v.search.view),
  )

  useEffect(() => {
    if (!data || !search.sel) return
    const key = search.sel
    const row = () => document.getElementById(rowId(key))
    if (arriving.current !== key) {
      const frame = window.requestAnimationFrame(() => row()?.scrollIntoView({ block: 'nearest' }))
      return () => window.cancelAnimationFrame(frame)
    }
    arriving.current = null
    const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    const scroll = window.setTimeout(
      () => {
        row()?.scrollIntoView({ block: 'center', behavior: still ? 'auto' : 'smooth' })
        setArrived(key)
      },
      still ? 0 : 240,
    )
    const clear = window.setTimeout(() => setArrived(null), ARRIVE_MS)
    return () => {
      window.clearTimeout(scroll)
      window.clearTimeout(clear)
    }
  }, [data, search.sel])

  useEffect(() => {
    if (!data) return
    const key = search.new
    if (!key) return
    const entry = allEntries.find((e) => e.id === key)
    if (!entry) return
    setHighlight(entry.key)
    const timer = window.setTimeout(() => setHighlight(null), HIGHLIGHT_MS)
    const frame = window.requestAnimationFrame(() =>
      document.getElementById(rowId(entry.key))?.scrollIntoView({ block: 'center' }),
    )
    return () => {
      window.clearTimeout(timer)
      window.cancelAnimationFrame(frame)
    }
  }, [data, search.new, allEntries])

  useEffect(() => {
    if (!data || !search.section) return
    const target = sections.find((s) => s.key === search.section)
    if (!target) return
    setCollapsed((prev) => {
      const next = new Set(prev)
      next.delete(kindGroupKey(target.label))
      return next
    })
    document.getElementById(`lib-sec-${search.section}`)?.scrollIntoView({ block: 'start' })
  }, [data, sections, search.section])

  useEffect(() => {
    if (!data || !search.open) return
    const folder = allEntries.find((e) => e.id === search.open)
    if (folder) document.getElementById(rowId(folder.key))?.scrollIntoView({ block: 'center' })
  }, [data, search.open, allEntries])

  const uploadRequested = search.upload === 1 && data?.add_menu.upload === true
  useEffect(() => {
    if (uploadRequested) setDialog({ type: 'upload' })
  }, [uploadRequested, setDialog])

  const copyLink = (entry: Entry) => {
    void copyText(new URL(entry.detailPath, window.location.origin).toString(), {
      copied: 'Link copied',
      failed: 'Could not copy the link. Open the item and copy it from the address bar.',
    })
  }

  const seeAll = (view: ViewId) => change({ view, sel: undefined })
  const openEntry = (entry: Entry) =>
    isGraphEntry(entry) ? exploreRef.current(entry.id) : change({ sel: entry.key })
  const defaultGroup =
    MULTI_KIND_VIEWS.has(slice) || (slim && slice === 'files' && term.trim() !== '')
      ? GROUP_KIND
      : GROUP_NONE
  const groupingId = search.group ?? defaultGroup
  const graphOn =
    slim && knowledgeOn && (slice === null || slice === 'files') && groupingId === GROUP_KIND
  const graphFound = useGraphMatches(api, term, graphOn)
  const insideFilesOn =
    surface === 'library' &&
    (slice === null || slice === 'data' || slice === 'files') &&
    term.trim().length >= 2
  const graphRows = useMemo(
    () => (graphOn && graphFound.data ? graphEntries(graphFound.data, term) : []),
    [graphOn, graphFound.data, term],
  )
  const listed = useMemo(
    () => (graphRows.length > 0 ? [...viewEntries, ...graphRows] : viewEntries),
    [viewEntries, graphRows],
  )
  const orderId = search.order ?? DEFAULT_ORDER
  const byKind = groupingId === GROUP_KIND
  const fieldScope = slice ?? ALL_VIEW
  const columnContext = {
    instanceName,
    view: fieldScope,
    fields: fieldsShown(fieldScope, byKind, drafts.display.fields),
    rows: shownEntries,
    byKind,
    alignExpand: shownEntries.some(isFolder),
    expanded: new Set(folders.filter((f) => folderRows.isOpen(f)).map((f) => f.key)),
    showUnverifiedTrust: data?.show_unverified_trust ?? false,
    onToggleFolder: folderRows.toggle,
    onToggleAgents: actions.toggleAgents,
    onShare: (entry: Entry) => setDialog({ type: 'share', entry }),
    onMakePrivate: (entry: Entry) => setDialog({ type: 'private', entry }),
    onMove: (entry: Entry) => setDialog({ type: 'move', files: [entry] }),
    onCopyLink: copyLink,
    onDetails: (entry: Entry) => openEntry(entry),
    detailsHref: (entry: Entry) =>
      isGraphEntry(entry)
        ? entry.detailPath
        : viewHref({ ...search, sel: entry.key }, surface, destination?.path),
  }

  const { rowProps, dropKey } = useRowDnd({
    uploadTargets: myFolders,
    lookup,
    moveFile: actions.moveFile,
    openDialog,
  })
  const rowClassName = (entry: Entry) =>
    dropKey === entry.key || highlight === entry.key
      ? 'index-row--target index-card--target'
      : arrived === entry.key
        ? 'index-row--arrive'
        : undefined

  const checkedEntries = [...checked].flatMap((k) => {
    const entry = byKey.get(k)
    return entry ? [entry] : []
  })
  const rowSelection: RowSelection<Entry> | undefined =
    slice !== 'files' || looseFiles.length < 2
      ? undefined
      : {
          selected: checked,
          onChange: setChecked,
          label: (row) => `Select ${row.name}`,
          selectable: isPairTarget,
          headLabel: 'Select all files',
        }

  const emptyLibrary = data !== undefined && allEntries.length === 0
  const tabCounts = Object.fromEntries(
    VIEW_IDS.map((id) => [
      id,
      allEntries.filter((e) => inView(id, e) && (!narrowed || visible(e))).length,
    ]),
  ) as Record<ViewId, number>
  const allCount = allEntries.filter((e) => !narrowed || visible(e)).length
  const slices = slim ? surfaceViews : surfaceViews.filter((id) => heldKinds.has(id))
  const showSlices = !narrowedPage && slices.length > 1
  const viewUnshared =
    slim && !user.isAdmin && slice !== null && !heldKinds.has(slice) && slice !== 'files'
  const elsewhereCount = narrowed && slice !== null ? allCount - tabCounts[slice] : 0

  const sectionByLabel = useMemo(() => new Map(sections.map((s) => [s.label, s])), [sections])
  const groupings = useMemo(
    () =>
      groupingsFor(sections, (label) => {
        const section = sectionByLabel.get(label)
        if (!section) return {}
        const { hint, band_link: band } = sectionInfo(section)
        return {
          anchorId: `lib-sec-${section.key}`,
          hint,
          end: band ? <AppLink href={band.href}>{band.label} →</AppLink> : undefined,
        }
      }),
    [sections, sectionByLabel],
  )
  const display: IndexDisplay<Entry> = {
    layout: {
      value: layout,
      onChange: (next) => {
        setLayout(next)
        writeStored(
          STORAGE_PREFIX[surface] + LAYOUT_STORAGE_KEY,
          next === 'grid' ? 'grid' : 'table',
        )
      },
    },
    grouping: {
      items:
        slim && slice === null
          ? cappedGroupings(groupings, seeAll, [search.sel, highlight])
          : groupings,
      value: groupingId,
      onChange: (next) => change({ group: next === defaultGroup ? undefined : next }),
    },
    ordering: {
      items: ORDERINGS,
      value: orderId,
      onChange: (next) => change({ order: next === DEFAULT_ORDER ? undefined : next }),
    },
    fields: {
      label: 'Columns',
      items: fieldDefs(fieldScope, byKind),
      shown: columnContext.fields,
      onChange: (fields) => drafts.setDisplay({ fields }),
    },
    changed:
      search.group !== undefined ||
      search.order !== undefined ||
      !sameDisplay(drafts.display, defaultDisplay()),
    onReset: () => {
      change({ group: undefined, order: undefined })
      drafts.setDisplay(defaultDisplay())
    },
  }

  const catalogDisplay: IndexDisplay<Entry> = {
    ordering: {
      items: CATALOG_ORDERINGS,
      value: search.order ?? CATALOG_DEFAULT_ORDER,
      onChange: (next) => change({ order: next === CATALOG_DEFAULT_ORDER ? undefined : next }),
    },
    changed: search.order !== undefined,
    onReset: () => change({ order: undefined }),
  }

  const toastStored = (stored: boolean, name: string) => {
    if (stored)
      toast.success(`Saved the view “${name}”`, {
        description: 'It stays in this browser for now.',
      })
    else
      toast.error(`“${name}” could not be stored`, {
        description: 'This browser blocks saving, so the view lasts until you reload.',
      })
  }
  const path = destination?.path ?? SURFACE_PATHS[surface]
  const router = useRouter()
  const routerContext = router.options.context as { bootstrap?: Bootstrap } | undefined
  const knowledgeSidebar =
    slim && routerContext?.bootstrap ? knowledgeNav(api, routerContext.bootstrap) : undefined
  const viewsModel: IndexViewsModel = {
    tabs: showSlices
      ? [
          {
            id: ALL_VIEW,
            label: ALL_LABEL,
            count: data ? allCount : undefined,
            href: path,
          },
          ...slices.map((id) => ({
            id,
            label: VIEW_LABELS[id],
            count: data ? tabCounts[id] : undefined,
            href: `${path}?view=${id}`,
          })),
        ]
      : [],
    activeId: showSlices ? (activeSaved?.id ?? slice ?? ALL_VIEW) : null,
    canSave: false,
    onSelect: (id) => {
      drafts.leaveView()
      const picked = id === ALL_VIEW ? undefined : (id as ViewId)
      const saved = store.views.find((v) => v.id === id)
      if (saved) {
        const next = { ...(drafts.draftSearch(id) ?? saved.search), v: id }
        onSearch(() => next)
      } else if (search.v) {
        onSearch(() => ({ view: picked }))
      } else {
        change({ view: picked, sel: undefined })
      }
    },
    saved: destination
      ? undefined
      : {
          views: savedHere.map((v) => ({
            id: v.id,
            name: v.name,
            description: v.description,
            lede: `A view you saved, starting from ${v.search.view ? VIEW_LABELS[v.search.view] : ALL_LABEL}.`,
            href: viewHref({ ...(drafts.draftSearch(v.id) ?? v.search), v: v.id }, surface),
          })),
          changedIds: drafts.changedIds,
          changed: drafts.viewChanged,
          note: null,
          onCreate: (draft) => {
            const { view: created, stored } = store.create(draft, effectiveSearch, drafts.display)
            drafts.leaveView()
            const next = { ...created.search, v: created.id, q: search.q }
            onSearch(() => next)
            toastStored(stored, created.name)
          },
          onUpdate: (id, draft) => {
            if (draft && id !== activeSaved?.id) {
              store.update(id, draft)
              return
            }
            store.update(id, { ...draft, search: effectiveSearch, display: drafts.display })
            drafts.clearDraft(id)
            onSearch((previous) => ({ ...previous, v: id }))
            toast.success(`Saved the view “${draft?.name ?? activeSaved?.name ?? ''}”`)
          },
          onReset: () => {
            if (!activeSaved) return
            drafts.clearDraft(activeSaved.id)
            const base = { ...activeSaved.search, v: activeSaved.id, q: search.q }
            onSearch(() => base)
          },
          onDelete: (id) => {
            const removed = store.views.find((v) => v.id === id)
            if (!removed) return
            const index = store.views.indexOf(removed)
            store.remove(id)
            drafts.clearDraft(id)
            if (search.v === id)
              onSearch(() => ({ view: removed.search.view ?? slice ?? undefined }))
            toast.success(`Deleted the view “${removed.name}”`, {
              action: {
                label: 'Undo',
                onClick: () => {
                  store.restore(removed, index)
                  onSearch(() => ({ ...removed.search, v: removed.id }))
                },
              },
            })
          },
        },
  }

  const connectNote =
    surface === 'library' && data && !data.connected && !dismissed ? (
      <Note
        tone="neutral"
        action={{
          label: 'Dismiss',
          onClick: () => {
            writeStored(CONNECT_DISMISS_KEY, '1')
            setDismissed(true)
          },
        }}
      >
        Connect your AI tools to give them access to the same knowledge.{' '}
        <AppLink href="/home#connect">Take {brand} to your tools →</AppLink>
      </Note>
    ) : null
  const loadErrors =
    data && data.load_errors.length > 0 && !emptyLibrary ? (
      <Note tone="warn">
        Some of your {surface === 'plugins' ? 'plugins' : 'library'} could not be loaded just now:{' '}
        {data.load_errors.join(', ')}. Everything below is up to date; reload to try again.
      </Note>
    ) : null
  const showDrafts = surface === 'plugins' && (!data || !narrowedPage || data.add_menu.build)

  const selected = lookup(search.sel)
  const overview = knowledge.overview.data
  const exploring = knowledgeOn && search.map === 'open'
  const explore = (entity: string | null) => {
    mapOpenedAt.current = historyIndex()
    change(
      { map: 'open', entity: entity ?? undefined, doc: undefined, sel: undefined },
      { push: true },
    )
  }
  exploreRef.current = explore
  const closeMap = () => {
    const opened = mapOpenedAt.current
    const now = historyIndex()
    mapOpenedAt.current = null
    if (opened !== null && now !== null && now > opened) window.history.go(opened - now)
    else if (slim) void router.navigate({ href: '/knowledge/map' })
    else change({ map: undefined, entity: undefined, doc: undefined })
  }
  const knowledgeCard =
    knowledgeOn && !slim && (overview === undefined || overview.nodes.length > 0) ? (
      <KnowledgeMapCard
        brand={brand}
        overview={overview}
        error={knowledge.overview.error}
        onDive={explore}
        view={mapView}
        onViewChange={chooseMapView}
      />
    ) : null

  const named = data?.destination ?? null
  const menu = addMenu(
    data,
    setDialog,
    surface,
    destination && surface === 'library'
      ? DESTINATION_VIEW[destination.key]
      : surface === 'plugins'
        ? (slice ?? undefined)
        : undefined,
  )
  const primaryAction = named && menu && 'menu' in menu ? { ...menu, label: named.add_label } : menu
  const title = SURFACE_TITLES[surface]
  const otherSurface: Surface = surface === 'plugins' ? 'library' : 'plugins'
  const noun = destination
    ? destination.title.toLowerCase()
    : surface === 'plugins'
      ? 'plugins'
      : 'the library'
  const catalog = surface === 'plugins' && !narrowedPage
  const definitions =
    surface === 'library' && !narrowedPage && !slim ? data?.definitions : undefined
  const subtitle = (
    <>
      {slim ? SLIM_LIBRARY_SUBTITLE : SURFACE_SUBTITLES[surface]}
      {definitions ? (
        <>
          {' '}
          <AppLink
            href={definitions.browse_href ?? '/semantic-layer'}
            title={definitionsHint(definitions)}
          >
            Definitions →
          </AppLink>
        </>
      ) : null}
    </>
  )
  const shownFacets = catalog ? facetList.filter((f) => CATALOG_FACETS.has(f.key)) : facetList
  const owners = rememberOwners(everyEntry)
  const ask: IndexAsk = {
    vocabulary: askVocabulary(surface, owners),
    apply: (intent) => {
      const { view: picked, selection: next } = askOutcome(intent, {
        selection,
        sections,
        facetKeys: new Set(shownFacets.map((f) => f.key)),
        hasYou: everyEntry.some((e) => ownerName(e.page.owner_label) === YOU),
      })
      onSearch((previous) =>
        nextSearch(
          withSelection(
            {
              ...previous,
              view: picked ?? (intent.kinds.length > 0 ? undefined : previous.view),
              q: intent.text || undefined,
              sel: undefined,
            },
            next,
          ),
        ),
      )
    },
  }
  const page: IndexPageBase & IndexPageSingle<Entry> = {
    header: destination
      ? {
          title: named?.h1 ?? destination.title,
          subtitle: destinationSubtitle(data),
          count: 'auto',
        }
      : slim
        ? {
            ...knowledgeHeader(slice === 'files' ? 'documents' : 'data'),
            ...(narrowedPage ? { count: 'auto' as const } : {}),
          }
        : narrowedPage
          ? { title, subtitle: data?.lede, count: 'auto' }
          : { title, subtitle },
    primaryAction,
    secondaryAction: newFolderAction(
      data,
      setDialog,
      narrowedPage ? 'files' : slice,
      heldKinds.has('files'),
    ),
    viewsModel: slim ? undefined : showSlices || savedHere.length > 0 ? viewsModel : undefined,
    nav: knowledgeSidebar,
    notice: (
      <>
        <MissingMemoryNote
          sectionKeys={data ? sections.map((s) => s.key) : undefined}
          requested={search.section}
          isAdmin={user.isAdmin}
          loadFailed={data?.load_errors.includes('memory') === true}
        />
        {loadErrors}
        {showDrafts && user.id && <DraftsGroup userId={user.id} />}
      </>
    ),
    query: {
      data: catalog ? catalogOrder(viewEntries) : listed,
      isPending: query.isPending,
      isError: query.isError,
    },
    search: {
      label: `Search ${noun}`,
      placeholder: destination ? `Search ${noun}…` : ASK_PLACEHOLDERS[surface],
      value: term,
      onChange: (q) => change({ q: q === '' ? undefined : q }),
      searchText: entrySearchText,
    },
    facets: {
      label: `Filter ${noun}`,
      list: shownFacets,
      selection,
      noun: 'item',
      onChange: (next: FacetSelection) =>
        onSearch((previous) => nextSearch(withSelection(previous, next))),
    },
    ask,
    display: catalog ? catalogDisplay : display,
    cards: catalog
      ? {
          card: catalogRow(columnContext),
          switchable: false,
          defaultView: 'cards',
          className: 'catalog-grid',
        }
      : { card: card(columnContext), className: 'library-cards' },
    body: {
      columns: makeColumns(columnContext),
      rowKey: (entry) => entry.key,
      rowActions: {
        quick: (entry, layoutView) =>
          layoutView === 'cards' && !catalog ? (
            <CardAction entry={entry} onToggle={actions.toggleAgents} onDetails={openEntry} />
          ) : null,
        menu: (entry) => (isGraphEntry(entry) ? [] : overflowItems(entry, columnContext)),
        label: (entry) => `Actions for ${entry.name}`,
      },
      actionsColumn: ACTIONS_COLUMN,
      tableExtraClassName: TABLE_CLASS,
      sharedCells: true,
      hideLoneHeader: true,
      onRowActivate: openEntry,
      selectedKey: search.sel ?? null,
      rowClassName,
      rowProps,
      nested: folderRows.nested,
      groups: catalog ? catalogGroups(slice, catalogOrder(viewEntries)) : undefined,
      selection: rowSelection,
      collapsed,
      onCollapsedChange: setCollapsed,
      ...(viewUnshared ? { emptyAction: null } : {}),
      footer: insideFilesOn ? (
        <>
          <DocumentHits
            search={(q, signal, narrow) => searchDocuments(api, q, undefined, signal, narrow)}
            q={term}
            formats={selection.format}
            title="Found inside files"
            emptyText={`No file you can open mentions “${term.trim()}” inside.`}
            showCollection
          />
          {connectNote}
        </>
      ) : (
        connectNote
      ),
      messages: {
        ...(insideFilesOn
          ? {
              nothingFound: `Nothing in this list matches “${term.trim()}”.`,
            }
          : {}),
        loading: `Loading ${noun}`,
        empty:
          destinationEmpty(data, emptyLibrary, user.isAdmin, primaryAction !== undefined) ??
          emptyMessage({
            surface,
            data,
            isAdmin: user.isAdmin,
            emptyLibrary,
            openDialog,
            headerUploads: offersUpload(primaryAction),
            view: slim ? slice : null,
          }),
        failed: (
          <>
            {destination
              ? `${destination.title} could not be loaded.`
              : `${surface === 'plugins' ? 'Plugins' : 'The library'} could not be loaded.`}{' '}
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => void query.refetch()}
            >
              Try again
            </Button>
          </>
        ),
        nothingFoundExtra:
          elsewhereCount > 0 || term ? (
            <>
              {elsewhereCount > 0 ? (
                <Button
                  type="button"
                  variant="invisible"
                  size="small"
                  onClick={() => change({ view: undefined, sel: undefined })}
                >
                  Show {elsewhereCount} in {ALL_LABEL}
                </Button>
              ) : null}
              {term && slim ? (
                <Button asChild variant="invisible" size="small">
                  <AppLink href={withQuery(knowledgePath('definitions'), term)}>
                    Search Knowledge
                  </AppLink>
                </Button>
              ) : null}
              {term && surface === 'library' && !slim && data?.definitions ? (
                <Button asChild variant="invisible" size="small">
                  <AppLink
                    href={withQuery(data.definitions.browse_href ?? '/semantic-layer', term)}
                  >
                    Search Definitions
                  </AppLink>
                </Button>
              ) : null}
              {term ? (
                <Button asChild variant="invisible" size="small">
                  <AppLink href={`${SURFACE_PATHS[otherSurface]}?q=${encodeURIComponent(term)}`}>
                    Search {otherSurface === 'plugins' ? 'Plugins' : 'the Library'}
                  </AppLink>
                </Button>
              ) : null}
            </>
          ) : undefined,
      },
    },
    intro: knowledgeCard,
    aside: libraryAside({
      entry: selected ?? null,
      client,
      onClose: () => change({ sel: undefined }),
      instanceName,
      brand,
      isAdmin: user.isAdmin,
      api,
      arrival: {
        connected: search.connected,
        connect_error: search.connect_error,
        retry: search.retry,
      },
      onShare: (entry) => setDialog({ type: 'share', entry }),
      onMakePrivate: (entry) => setDialog({ type: 'private', entry }),
      onToggleAgents: actions.toggleAgents,
      onMove: (entry) => setDialog({ type: 'move', files: [entry] }),
      onCopyLink: copyLink,
      catalog,
      packageTables: slim,
    }),
  }

  const close = () => {
    const returnTo = opener.current
    opener.current = null
    setDialogState(null)
    if (search.upload !== undefined) change({ upload: undefined })
    if (returnTo) window.setTimeout(() => returnTo.isConnected && returnTo.focus(), FOCUS_RETURN_MS)
  }

  const explorer = exploring ? (
    <KnowledgeExplorer
      brand={brand}
      knowledge={knowledge}
      entityId={search.entity}
      claimId={search.doc}
      folderOf={(corpusId) => knowledgeFolders.get(corpusId)}
      onSelect={(id) => change({ entity: id ?? undefined, doc: undefined }, { push: true })}
      onBack={(steps) => window.history.go(-steps)}
      linkTo={(id) => `${window.location.origin}/library?map=open&entity=${encodeURIComponent(id)}`}
      onOpenClaim={(claimId) => change({ doc: claimId ?? undefined })}
      onShowInLibrary={(param, value) =>
        change({
          [param]: joinValues([value]),
          map: undefined,
          entity: undefined,
          doc: undefined,
          view: undefined,
        })
      }
      canShowInLibrary={(param, value) =>
        allEntries.some((e) =>
          (
            ((e.page as unknown as Record<string, unknown>)[
              `entity_${FACET_KEY_OF_PARAM[param]}`
            ] as string[] | undefined) ?? []
          ).includes(value),
        )
      }
      onClose={closeMap}
      view={mapView}
      onViewChange={chooseMapView}
    />
  ) : null

  const overlays = (
    <>
      {explorer}
      <LibraryDialogs
        api={api}
        brand={brand}
        onUploaded={(kind) => {
          if (kind === 'plugin') change({ view: 'plugins', sel: undefined, v: undefined })
          else if (kind === 'skill') change({ view: 'skills', sel: undefined, v: undefined })
        }}
        client={client}
        isAdmin={user.isAdmin}
        dialog={dialog}
        openDialog={openDialog}
        close={close}
        actions={actions}
        myFolders={myFolders}
        folders={folders}
        pairCandidates={looseFiles.filter(visible)}
        canCreateFolder={looseFiles.length >= 2}
        checked={checkedEntries}
        clearChecked={() => setChecked(new Set())}
        onCreated={(created: CreatedCollection | undefined) => {
          void queryClient
            .invalidateQueries({ queryKey: KEYS.all })
            .then(() => created && change({ new: created.id, upload: undefined }))
        }}
      />
    </>
  )

  return { page, overlays }
}
