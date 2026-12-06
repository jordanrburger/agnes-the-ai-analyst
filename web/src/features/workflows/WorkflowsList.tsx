import { useLocation } from '@tanstack/react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import {
  DisplayMenu,
  IndexPage,
  Note,
  ViewTabs,
  type Facet,
  type Column,
  type FacetSelection,
  type IndexView,
  type StateMessage,
} from '../../patterns'
import { useUrlSearchTerm } from '../../patterns/listState'
import { useLookNext } from '../../patterns/look'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { useNarrow } from '../../patterns/useNarrow'
import { AddToSpaceDialog } from '../artifacts-filters/AddToSpaceDialog'
import { ArtifactCard, QuickLookButton, type RowContext } from '../artifacts-filters/columns'
import { SearchBox } from '../artifacts-filters/SearchBox'
import type { ArtifactRowData } from '../artifacts-filters/types'
import { workflowsApi } from './api'
import { ORDERINGS, searchText, startsWord, workflowColumns, workflowHref } from './columns'
import { LIST_KEY } from './keys'
import {
  isDraftRow,
  STARTS_ORDER,
  workflowCardStatus,
  workflowMenu,
  WorkflowPreview,
  workflowRow,
  type RowActions,
} from './listCards'
import { splitList, type WorkflowsSearch } from './listState'
import { workflowPage } from './paths'
import { workflowState } from './present'
import { runMark } from './runs'
import { SpaceFolders, spaceTitle, workflowFolders } from './SpaceFolders'
import type { Viewer, WorkflowListItem } from './types'
import { usePauseResume } from './usePauseResume'
import { useStartRun } from './useRunNow'
import { useLoadWaitingRuns } from './waitingRuns'
import { WorkflowDetailsPanel } from './WorkflowDetailsPanel'

const NOT_RUN = "Hasn't run yet"
const RENDER_STEP = 48

export const PERSONAL_WORKFLOWS = (row: WorkflowListItem) => !row.instance
export const SERVICE_WORKFLOWS = (row: WorkflowListItem) => Boolean(row.instance)

function lastRunWord(row: WorkflowListItem): string[] {
  if (row.last_run)
    return [runMark({ state: row.last_run.status, cancel_requested_at: null }).label]
  return row.active_version ? [NOT_RUN] : []
}

const STATE_FACET: Facet<WorkflowListItem> = {
  key: 'state',
  label: 'State',
  values: (row) => [workflowState(row).label],
  order: ['Active', 'Paused', 'Draft'],
}

const RUN_FACET: Facet<WorkflowListItem> = {
  key: 'run',
  label: 'Last run',
  values: lastRunWord,
  order: ['Failed', 'Needs you', 'Running', 'Found something', NOT_RUN],
}

const STARTS_FACET: Facet<WorkflowListItem> = {
  key: 'starts',
  label: 'Starts',
  values: (row) => {
    const word = startsWord(row)
    return word ? [word] : []
  },
  order: STARTS_ORDER,
}

function spaceFacet(rows: readonly WorkflowListItem[]): Facet<WorkflowListItem> {
  return {
    key: 'space',
    label: 'Space',
    values: (row) => (row.spaces ?? []).map((space) => space.id),
    display: (id) => spaceTitle(rows, id) ?? 'Space',
    single: true,
  }
}

export interface WorkflowsListView {
  id: string
  label: string
  href: string
  hint?: string
  keep: (row: WorkflowListItem) => boolean
  empty?: StateMessage
}

export interface WorkflowsListViews {
  items: WorkflowsListView[]
  active: string
  onSelect: (id: string) => void
}

export interface WorkflowsListProps {
  api: ApiClient
  viewer: Viewer
  search: WorkflowsSearch
  onSearchChange: (patch: Partial<WorkflowsSearch>, options?: { replace?: boolean }) => void
  onOpen: (href: string) => void
  include: (row: WorkflowListItem) => boolean
  title: string
  subtitle?: string
  primaryAction?: { label: string; onClick: () => void }
  views?: WorkflowsListViews
  extraFacets?: Facet<WorkflowListItem>[]
  extraColumns?: (rows: readonly WorkflowListItem[]) => Column<WorkflowListItem>[]
  messages: { empty: ReactNode | StateMessage; off?: ReactNode }
  extraSections?: ReactNode
  dialogs?: ReactNode
}

export function WorkflowsList({
  api,
  viewer,
  search,
  onSearchChange,
  onOpen,
  include,
  title,
  subtitle,
  primaryAction,
  views,
  extraFacets = [],
  extraColumns,
  messages,
  extraSections,
  dialogs,
}: WorkflowsListProps) {
  const enabled = messages.off === undefined
  const lookNext = useLookNext()
  const narrow = useNarrow()
  const client = useMemo(() => workflowsApi(api), [api])
  const workflows = useQuery({ queryKey: LIST_KEY, queryFn: client.list, enabled })
  const { term, setTerm } = useUrlSearchTerm()
  const searchRef = useRef<HTMLInputElement | null>(null)
  useLoadWaitingRuns(api, enabled)
  const starting = useStartRun(api)
  const pausing = usePauseResume(api)
  const update = (patch: Partial<WorkflowsSearch>) => onSearchChange(patch, { replace: true })
  const queryClient = useQueryClient()
  const location = useLocation()
  const [spacing, setSpacing] = useState<ArtifactRowData[] | null>(null)
  const spacesOn = enabled && workflows.data?.spacesEnabled === true
  const activeView = views?.items.find((item) => item.id === views.active)
  const layout: IndexView = search.layout === 'list' ? 'table' : 'cards'
  const sort = search.sort ?? 'updated'
  const own = useMemo(
    () => (enabled ? workflows.data?.rows.filter(include) : []),
    [workflows.data, include, enabled],
  )
  const rows = useMemo(() => {
    if (!own) return undefined
    const inScope = activeView ? own.filter(activeView.keep) : own
    const found = lookNext
      ? inScope.filter((row) => matchesAllTerms(searchText(row), term))
      : inScope
    const ordering = ORDERINGS.find((o) => o.id === sort) ?? ORDERINGS[0]
    return ordering?.compare ? [...found].sort(ordering.compare) : found
  }, [own, activeView, lookNext, term, sort])
  const columns = useMemo(
    () => [...workflowColumns(), ...(extraColumns?.(rows ?? []) ?? [])],
    [rows, extraColumns],
  )
  const folders = useMemo(() => workflowFolders(own ?? []), [own])
  const facetList = [
    STATE_FACET,
    RUN_FACET,
    STARTS_FACET,
    ...(spacesOn && folders.length > 0 ? [spaceFacet(own ?? [])] : []),
    ...extraFacets,
  ]
  const filtering =
    term !== '' ||
    facetList.some(
      (facet) =>
        splitList(search[facet.key as keyof WorkflowsSearch] as string | undefined).length > 0,
    )
  const folderHref = (id: string) => {
    const params = new URLSearchParams(location.searchStr)
    params.set('space', id)
    params.delete('sel')
    return `${location.pathname}?${params.toString()}`
  }
  const selection: FacetSelection = Object.fromEntries(
    facetList.map((facet) => [
      facet.key,
      splitList(search[facet.key as keyof WorkflowsSearch] as string | undefined),
    ]),
  )
  const ctx: RowContext = {
    me: viewer.id ?? null,
    cardDate: sort === 'created' ? 'created' : 'edited',
    checked: new Set(),
    onCheck: () => undefined,
    detailsHref: (row, hash) => {
      const base = row.workflow ? workflowHref(row.workflow) : workflowPage(row.id, undefined)
      return `${base}${hash ? `#${hash}` : ''}`
    },
    onWatch: () => undefined,
    onCopyLink: () => undefined,
    onSetStatus: () => undefined,
    onTrash: () => undefined,
    onRestore: () => undefined,
    show: (property) => property === 'made_by' || property === 'edited' || property === 'status',
    look: lookNext,
    kinds: false,
    selectable: false,
    status: lookNext ? undefined : workflowCardStatus,
    quiet: isDraftRow,
    onQuickLook: (row) => update({ sel: row.id }),
  }
  const actions: RowActions = {
    viewer,
    busy: starting.busy || pausing.busy,
    onRun: (row) => starting.start({ id: row.artifact_id, instance: row.instance }),
    onPause: (row) => pausing.pause(row.artifact_id),
    onResume: (row) => pausing.resume(row.artifact_id),
    onQuickLook: (row) => update({ sel: row.artifact_id }),
    onAddToSpace: spacesOn ? (row) => setSpacing([workflowRow(row)]) : undefined,
  }
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== ' ' || event.metaKey || event.ctrlKey || event.altKey) return
      if (document.querySelector('[role="dialog"][data-state="open"]')) return
      const target = event.target instanceof HTMLElement ? event.target : null
      const id = target?.closest<HTMLElement>('[data-row-title]')?.dataset.rowTitle
      if (!id) return
      event.preventDefault()
      onSearchChange({ sel: id })
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onSearchChange])

  const headerSearch = lookNext ? (
    <div className="fbar__search page-search" role="search">
      <SearchBox
        q={term || undefined}
        label="Find workflows"
        placeholder="Find workflows"
        inputRef={searchRef}
        onCommit={setTerm}
      />
    </div>
  ) : undefined

  return (
    <IndexPage<WorkflowListItem>
      header={{
        title,
        count: 'auto',
        subtitle,
        secondaryAction: headerSearch,
      }}
      primaryAction={primaryAction}
      views={
        views ? (
          <ViewTabs
            views={views.items.map((item) => ({
              id: item.id,
              label: item.label,
              count: own?.filter(item.keep).length,
              href: item.href,
              hint: item.hint,
            }))}
            activeId={views.active}
            onSelect={views.onSelect}
            compact={lookNext}
            narrow={narrow}
          />
        ) : undefined
      }
      search={
        lookNext
          ? {
              label: 'Find workflows',
              value: term,
              onChange: setTerm,
              server: true,
              drawn: { inputRef: searchRef },
            }
          : {
              label: 'Search workflows',
              placeholder: 'Search by name or owner',
              value: term,
              onChange: setTerm,
              searchText,
            }
      }
      facets={{
        label: 'Filter workflows',
        noun: 'workflow',
        list: facetList,
        selection,
        onChange: (next: FacetSelection) =>
          update(
            Object.fromEntries(
              facetList.map((facet) => [facet.key, (next[facet.key] ?? []).join(',') || undefined]),
            ),
          ),
      }}
      display={
        <DisplayMenu
          compact={lookNext || undefined}
          layout={{
            value: layout === 'cards' ? 'grid' : 'list',
            onChange: (next) => update({ layout: next === 'list' ? 'list' : undefined }),
          }}
          ordering={{
            items: ORDERINGS.map((o) => ({ value: o.id, label: o.label })),
            value: sort,
            onChange: (next) => update({ sort: next === 'updated' ? undefined : next }),
          }}
        />
      }
      cards={{
        card: (row: WorkflowListItem, { actions }) => (
          <ArtifactCard
            row={workflowRow(row)}
            ctx={{ ...ctx, rowMenu: () => actions }}
            preview={<WorkflowPreview row={row} />}
          />
        ),
        view: narrow ? 'cards' : layout,
        switchable: false,
        className: lookNext ? 'artifact-cards' : undefined,
      }}
      notice={
        workflows.data?.truncated ? (
          <Note role="status" tone="warn">
            Showing the most recently changed workflows; the list may be incomplete. Narrow it with
            the search and filters.
          </Note>
        ) : undefined
      }
      beforeBody={
        spacesOn && !filtering ? (
          <SpaceFolders folders={folders} layout={narrow ? 'cards' : layout} hrefFor={folderHref} />
        ) : undefined
      }
      renderStep={RENDER_STEP}
      query={{
        data: rows,
        isPending: enabled && workflows.isPending,
        isError: workflows.isError,
        error: workflows.error,
      }}
      body={{
        columns,
        rowKey: (row) => row.artifact_id,
        onRowActivate: (row) => onOpen(workflowHref(row)),
        rowActions: {
          quick: (row, shown) =>
            shown === 'table' ? <QuickLookButton row={workflowRow(row)} ctx={ctx} /> : null,
          menu: (row) => workflowMenu(row, actions),
          label: (row) => `Actions for ${workflowRow(row).title}`,
        },
        footer: extraSections,
        messages: {
          loading: 'Loading workflows…',
          empty:
            messages.off ??
            ((own?.length ?? 0) > 0 && activeView?.empty ? activeView.empty : messages.empty),
          failed: workflows.error ? 'Failed to load: ' + humanError(workflows.error) : undefined,
        },
      }}
    >
      <WorkflowDetailsPanel
        api={api}
        row={own?.find((row) => row.artifact_id === search.sel) ?? null}
        actions={actions}
        onClose={() => update({ sel: undefined })}
      />
      {spacing ? (
        <AddToSpaceDialog
          api={api}
          artifacts={spacing}
          onDone={() => {
            setSpacing(null)
            void queryClient.invalidateQueries({ queryKey: LIST_KEY })
          }}
        />
      ) : null}
      {dialogs}
    </IndexPage>
  )
}
