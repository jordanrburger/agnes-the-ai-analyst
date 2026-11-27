import { StateView } from '../../patterns'
import { LibraryHome } from './LibraryHome'
import { HIDDEN_VIEWS, MULTI_KIND_VIEWS, tabOfSection } from './state'
import { alwaysLede } from './views'
import { isAlwaysUsed, showsAgentsColumn } from './AgentsUseIt'
import { Button } from '@keboola/design'
import { toast } from '../../patterns/toast'
import { copyText } from '../../patterns/useCopy'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  KindGlyph,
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
import { DraftsGroup } from './DraftsGroup'
import { destinationEmpty, destinationSubtitle } from './destination'
import { emptyMessage } from './emptyStates'
import { ADMIN_VISIBLE, buildFacets, entrySearchText, matchesTerm } from './facets'
import { useFolderRows } from './FolderRows'
import { libraryAside } from './LibraryDrawer'
import { LibraryDialogs } from './LibraryDialogs'
import {
  DEFAULT_ORDER,
  entryView,
  FIELDS_STORAGE_KEY,
  GROUP_KIND,
  GROUP_NONE,
  groupingsFor,
  inView,
  isNarrowed,
  LAYOUT_STORAGE_KEY,
  nextSearch,
  ORDERINGS,
  sameSearch,
  selectionOf,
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
  type ViewId,
} from './types'
import { useLibraryActions } from './useLibraryActions'
import { rowId, useRowDnd } from './useRowDnd'
import {
  defaultDisplay,
  sameDisplay,
  savedConfig,
  viewHref,
  viewLede,
  VIEW_LABELS,
  type LibraryDisplay,
} from './views'
import { DocumentHits, searchDocuments } from '../library/DocumentHits'
import { MissingMemoryNote } from '../library/MissingMemoryNote'
import { pluralWord, pluralize } from '../../patterns/pluralize'

const CONNECT_DISMISS_KEY = 'library-foot'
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
  api: ApiClient
  search: LibrarySearch
  user: { id: string; isAdmin: boolean }
  brand: string
  branded?: boolean
  instanceName: string
  onSearch: (next: (previous: LibrarySearch) => LibrarySearch) => void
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

export function useLibraryPage({
  api,
  search,
  user,
  brand,
  branded,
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

  const [layout, setLayout] = useState<DisplayLayout>(() =>
    readStored(LAYOUT_STORAGE_KEY, (raw) => (raw === 'grid' ? 'grid' : 'list'), 'list'),
  )
  const [baseFields, setBaseFields] = useState<string[] | null>(() =>
    readStored<string[] | null>(
      FIELDS_STORAGE_KEY,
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
  const [highlight, setHighlight] = useState<string | null>(null)
  const [arrived, setArrived] = useState<string | null>(null)
  const arriving = useRef<string | null>(null)
  const [dismissed, setDismissed] = useState(() =>
    readStored(CONNECT_DISMISS_KEY, (raw) => raw === '1', false),
  )

  const sections = useMemo(() => data?.sections ?? [], [data])
  const narrowedPage = data?.narrowed === true
  const view: ViewId = destination
    ? (DESTINATION_VIEW[destination.key] ?? 'all')
    : narrowedPage
      ? 'all'
      : entryView(search, sections)
  const term = search.q ?? ''
  const insideFilesOn =
    !destination &&
    (view === 'all' || view === 'data' || view === 'files') &&
    term.trim().length >= 2
  const selection = useMemo(() => selectionOf(search), [search])

  const everyEntry = useMemo(() => sections.flatMap(entriesOf), [sections])
  const showAdminOnly = Boolean(selection.sharing?.includes(ADMIN_VISIBLE))
  const allEntries = useMemo(
    () =>
      showAdminOnly ? everyEntry : everyEntry.filter((e) => e.page.ownership !== 'admin_visible'),
    [everyEntry, showAdminOnly],
  )
  const viewEntries = useMemo(
    () => allEntries.filter((entry) => inView(view, entry)),
    [allEntries, view],
  )
  const entityFacets = data?.entity_facets
  const allFacets = useMemo(
    () => buildFacets(everyEntry, entityFacets ?? []),
    [everyEntry, entityFacets],
  )
  const facetList = useMemo(() => {
    const adminOnly = everyEntry.some(
      (entry) => entry.page.ownership === 'admin_visible' && inView(view, entry),
    )
    const own = buildFacets(viewEntries, entityFacets ?? []).map((f) =>
      f.key === 'sharing' && adminOnly ? { ...f, options: [ADMIN_VISIBLE] } : f,
    )
    const have = new Set(own.map((f) => f.key))
    return [...own, ...allFacets.filter((f) => !have.has(f.key) && selection[f.key])]
  }, [everyEntry, view, viewEntries, entityFacets, allFacets, selection])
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
  const lookup = (key: string | undefined) =>
    key === undefined ? undefined : (byKey.get(key) ?? folderRows.childOf(key))

  const change = useCallback(
    (patch: Partial<LibrarySearch>) =>
      onSearch((previous) => {
        const next = { ...previous, view: previous.view ?? view, ...patch }
        if ('sel' in patch && patch.sel !== previous.sel)
          Object.assign(next, { connected: undefined, connect_error: undefined, retry: undefined })
        return nextSearch(next)
      }),
    [onSearch, view],
  )

  const store = useSavedViews<LibrarySearch, LibraryDisplay>(savedConfig)
  const effectiveSearch = viewSearch({ ...search, view })
  const drafts = useViewDrafts<LibrarySearch, LibraryDisplay>({
    views: store.views,
    activeId: search.v,
    search: effectiveSearch,
    baseDisplay: { fields: baseFields },
    onBaseDisplay: (next) => {
      setBaseFields(next.fields)
      writeStored(FIELDS_STORAGE_KEY, JSON.stringify(next.fields))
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

  useEffect(() => {
    if (!data || !search.sel || !search.view) return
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
  }, [data, search.sel, search.view])

  useEffect(() => {
    if (!data) return
    const key = search.new
    if (!key) return
    const entry = allEntries.find((e) => e.id === key)
    if (!entry) return
    setHighlight(entry.key)
    const timer = window.setTimeout(() => setHighlight(null), HIGHLIGHT_MS)
    document.getElementById(rowId(entry.key))?.scrollIntoView({ block: 'center' })
    return () => window.clearTimeout(timer)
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

  const defaultGroup = MULTI_KIND_VIEWS.has(view) ? GROUP_KIND : GROUP_NONE
  const groupingId = search.group ?? defaultGroup
  const orderId = search.order ?? DEFAULT_ORDER
  const byKind = groupingId === GROUP_KIND
  const columnContext = {
    instanceName,
    view,
    fields: fieldsShown(view, byKind, drafts.display.fields),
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
    onDetails: (entry: Entry) => change({ sel: entry.key }),
    detailsHref: (entry: Entry) => viewHref({ ...search, view, sel: entry.key }, destination?.path),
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
    view !== 'files' || looseFiles.length < 2
      ? undefined
      : {
          selected: checked,
          onChange: setChecked,
          label: (row) => `Select ${row.name}`,
          selectable: isPairTarget,
          headLabel: 'Select all files',
        }

  const emptyLibrary = data !== undefined && allEntries.length === 0
  const otherMatches = narrowed && view !== 'all' ? allEntries.filter(visible).length : 0
  const tabCounts = Object.fromEntries(
    VIEW_IDS.map((id) => [
      id,
      allEntries.filter((e) => inView(id, e) && (!narrowed || visible(e))).length,
    ]),
  ) as Record<ViewId, number>
  const heldKinds = new Set(VIEW_IDS.filter((id) => allEntries.some((e) => inView(id, e))))
  const moreInAll = tabCounts.all - tabCounts[view]
  const moreElsewhere =
    narrowed && !narrowedPage && view !== 'all' && shownEntries.length > 0 && moreInAll > 0
      ? moreInAll
      : 0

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
        writeStored(LAYOUT_STORAGE_KEY, next === 'grid' ? 'grid' : 'table')
      },
    },
    grouping: {
      items: groupings,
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
      items: fieldDefs(view, byKind),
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
  const ledeFor = (id: ViewId) => {
    const lede = viewLede(id, data, brand)
    const rows = allEntries.filter((e) => inView(id, e) && !e.parentKey)
    const always = alwaysLede(id, brand)
    if (!always || rows.length === 0 || showsAgentsColumn(rows) || !rows.every(isAlwaysUsed))
      return lede
    return lede ? `${lede} ${always}` : always
  }
  const viewsModel: IndexViewsModel = {
    tabs: narrowedPage
      ? []
      : VIEW_IDS.filter(
          (id) => (heldKinds.has(id) && !HIDDEN_VIEWS.has(id)) || id === 'all' || id === view,
        ).map((id) => ({
          id,
          label: VIEW_LABELS[id],
          lede: ledeFor(id),
          count: data && id !== 'all' ? tabCounts[id] : undefined,
          href: `/library?view=${id}`,
        })),
    places: data?.definitions
      ? [
          {
            id: 'definitions',
            label: 'Definitions',
            hint: definitionsHint(data.definitions),
            icon: <KindGlyph kind="definitions" size={16} />,
            href: data.definitions.browse_href ?? '/semantic-layer',
          },
        ]
      : [],
    activeId: narrowedPage ? null : (activeSaved?.id ?? view),
    canSave: false,
    onSelect: (id, kind) => {
      drafts.leaveView()
      if (kind === 'place') {
        window.location.assign(data?.definitions?.browse_href ?? '/semantic-layer')
        return
      }
      const saved = store.views.find((v) => v.id === id)
      if (saved) {
        const next = { ...(drafts.draftSearch(id) ?? saved.search), v: id }
        onSearch(() => next)
      } else if (search.v) {
        onSearch(() => ({ view: id as ViewId }))
      } else {
        change({ view: id as ViewId, sel: undefined })
      }
    },
    saved: destination
      ? undefined
      : {
          views: store.views.map((v) => ({
            id: v.id,
            name: v.name,
            description: v.description,
            lede: `A view you saved, starting from ${VIEW_LABELS[v.search.view ?? 'all']}.`,
            href: viewHref({ ...(drafts.draftSearch(v.id) ?? v.search), v: v.id }),
          })),
          changedIds: drafts.changedIds,
          changed: drafts.viewChanged,
          note: moreElsewhere > 0 ? `${moreElsewhere} more in All` : null,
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
            if (search.v === id) onSearch(() => ({ view: removed.search.view ?? view }))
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
    data && !data.connected && !dismissed ? (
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
        Some of your library could not be loaded just now: {data.load_errors.join(', ')}. Everything
        below is up to date; reload to try again.
      </Note>
    ) : null
  const showDrafts =
    (view === 'all' || view === 'skills') && (!data || !narrowedPage || data.add_menu.build)

  const selected = lookup(search.sel)

  const named = data?.destination ?? null
  const menu = addMenu(data, setDialog, view)
  const primaryAction = named && menu && 'menu' in menu ? { ...menu, label: named.add_label } : menu
  const noun = destination ? destination.title.toLowerCase() : 'the library'
  const page: IndexPageBase & IndexPageSingle<Entry> = {
    header: destination
      ? {
          title: named?.h1 ?? destination.title,
          subtitle: destinationSubtitle(data),
          count: 'auto',
        }
      : narrowedPage
        ? { title: 'Library', subtitle: data?.lede, count: 'auto' }
        : { title: 'Library' },
    primaryAction,
    secondaryAction: newFolderAction(data, setDialog, narrowedPage ? 'files' : view),
    viewsModel,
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
    query: { data: viewEntries, isPending: query.isPending, isError: query.isError },
    search: {
      label: `Search ${noun}`,
      placeholder: `Search ${noun}…`,
      value: term,
      onChange: (q) => change({ q: q === '' ? undefined : q }),
      searchText: entrySearchText,
    },
    facets: {
      label: `Filter ${noun}`,
      list: facetList,
      selection,
      noun: 'item',
      onChange: (next: FacetSelection) =>
        onSearch((previous) =>
          nextSearch(withSelection({ ...previous, view: previous.view ?? view }, next)),
        ),
    },
    display,
    cards: { card: card(columnContext) },
    body: {
      columns: makeColumns(columnContext),
      rowKey: (entry) => entry.key,
      rowActions: {
        quick: (entry, layoutView) =>
          layoutView === 'cards' ? (
            <CardAction
              entry={entry}
              onToggle={actions.toggleAgents}
              onDetails={(e) => change({ sel: e.key })}
            />
          ) : null,
        menu: (entry) => overflowItems(entry, columnContext),
        label: (entry) => `Actions for ${entry.name}`,
      },
      actionsColumn: ACTIONS_COLUMN,
      tableExtraClassName: TABLE_CLASS,
      sharedCells: true,
      onRowActivate: (entry) => change({ sel: entry.key }),
      selectedKey: search.sel ?? null,
      rowClassName,
      rowProps,
      nested: folderRows.nested,
      selection: rowSelection,
      collapsed,
      onCollapsedChange: setCollapsed,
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
            data,
            isAdmin: user.isAdmin,
            emptyLibrary,
            openDialog,
            headerUploads: offersUpload(primaryAction),
          }),
        failed: (
          <>
            {destination
              ? `${destination.title} could not be loaded.`
              : 'The library could not be loaded.'}{' '}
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
          otherMatches > 0 ? (
            <Button
              type="button"
              variant="primary"
              size="small"
              onClick={() => change({ view: 'all' })}
            >
              Show {otherMatches} in All
            </Button>
          ) : undefined,
      },
    },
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
    }),
  }

  const showHome =
    view === 'all' &&
    !term &&
    appliedCount(selection) === 0 &&
    search.group === undefined &&
    search.order === undefined &&
    search.v === undefined &&
    search.new === undefined &&
    search.open === undefined &&
    !narrowedPage &&
    !emptyLibrary &&
    !query.isError
  const homeSearch = useRef<HTMLInputElement | null>(null)
  const wasHome = useRef(showHome)
  useEffect(() => {
    if (wasHome.current === showHome) return
    wasHome.current = showHome
    if (showHome ? term !== '' : term === '') return
    const input = document.querySelector<HTMLInputElement>('input[aria-label="Search the library"]')
    if (!input) return
    input.focus({ preventScroll: true })
    input.setSelectionRange(input.value.length, input.value.length)
  }, [showHome, term])
  const homePage: IndexPageProps<Entry> = {
    header: page.header,
    primaryAction: page.primaryAction,
    viewsModel,
    notice: page.notice,
    aside: page.aside,
    searchRef: homeSearch,
    sections: query.isPending ? (
      <StateView state="loading" message="Loading the library" />
    ) : (
      <LibraryHome
        entries={allEntries}
        brand={brand}
        branded={branded}
        ctx={columnContext}
        q={search.q}
        searchRef={homeSearch}
        onSearch={(q) => change({ q: q === '' ? undefined : q })}
        onDetails={(entry) => {
          arriving.current = entry.key
          change({ view: tabOfSection(entry.section.key) ?? 'all', sel: entry.key })
        }}
        onOpenView={(next) => change({ view: next })}
      />
    ),
  }

  const close = () => {
    const returnTo = opener.current
    opener.current = null
    setDialogState(null)
    if (search.upload !== undefined) change({ upload: undefined })
    if (returnTo) window.setTimeout(() => returnTo.isConnected && returnTo.focus(), FOCUS_RETURN_MS)
  }

  const overlays = (
    <LibraryDialogs
      api={api}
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
  )

  return { page: showHome ? homePage : page, overlays }
}
