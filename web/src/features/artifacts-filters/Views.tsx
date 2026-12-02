import { Button, FormGroup, TextInput } from '@keboola/design'
import { Layers, Palette, Trash2 } from '@keboola/design/icons'
import { useEffect, useState, type ReactNode } from 'react'
import {
  ConfirmAction,
  ViewTabs,
  type ViewBarActions,
  type ViewBarEditing,
  type ViewBarProps,
  type ViewPlace,
  type ViewTab,
} from '../../patterns'
import { MAX_VIEW_DESCRIPTION, MAX_VIEW_NAME } from '../../patterns/savedViews'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { T } from './styles'
import { parseDisplay, storedDisplay, type DisplayPrefs } from './Display'
import {
  DRAFT,
  FACET_KEYS,
  FINAL,
  PLACE_TITLES,
  defaultSort,
  isLibraryView,
  isRecentView,
  joinValues,
  nextSearch,
  selectionOf,
  splitValues,
  withoutStatusFilter,
  type FiltersSearch,
  type Place,
} from './state'

export interface SavedView {
  id: string
  name: string
  description?: string
  search: FiltersSearch
  display: DisplayPrefs
}

export type ViewDraft = Pick<SavedView, 'name' | 'description'>

type ViewContent = Pick<SavedView, 'search' | 'display'>

export function shownView(view: ViewContent, statusOn: boolean): ViewContent {
  if (statusOn) return view
  return {
    search: withoutStatusFilter(view.search),
    display: view.display.group === 'status' ? { ...view.display, group: 'none' } : view.display,
  }
}

export function keepingHiddenStatus(
  next: ViewContent,
  stored: ViewContent,
  statusOn: boolean,
): ViewContent {
  if (statusOn) return next
  const values = splitValues(next.search.state)
  const storedValues = splitValues(stored.search.state)
  const kept = storedValues.filter((v) => values.includes(v) || v === DRAFT || v === FINAL)
  const state = joinValues([...kept, ...values.filter((v) => !storedValues.includes(v))])
  const search = { ...next.search }
  if (state) search.state = state
  else delete search.state
  const display =
    stored.display.group === 'status' && next.display.group === 'none'
      ? { ...next.display, group: stored.display.group }
      : next.display
  return { search, display }
}

const storageKey = (me: string | null) => `agnes.artifacts-filters.views.${me ?? 'anonymous'}`

function readViews(me: string | null): SavedView[] {
  try {
    const raw = window.localStorage.getItem(storageKey(me))
    const parsed: unknown = raw ? JSON.parse(raw) : []
    if (!Array.isArray(parsed)) return []
    return parsed.flatMap((item) => {
      if (!item || typeof item !== 'object') return []
      const view = item as Partial<SavedView>
      if (typeof view.id !== 'string' || typeof view.name !== 'string') return []
      const search = viewSearch(nextSearch((view.search ?? {}) as FiltersSearch))
      if (isLibraryView(search.view) || isRecentView(search.view)) return []
      return [
        {
          id: view.id,
          name: view.name,
          description: typeof view.description === 'string' ? view.description : undefined,
          search,
          display: parseDisplay(view.display),
        },
      ]
    })
  } catch {
    return []
  }
}

function writeViews(me: string | null, views: readonly SavedView[]): boolean {
  try {
    window.localStorage.setItem(
      storageKey(me),
      JSON.stringify(views.map((view) => ({ ...view, display: storedDisplay(view.display) }))),
    )
    return true
  } catch {
    return false
  }
}

function newId(): string {
  return `v${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`
}

export function viewSearch(search: FiltersSearch): FiltersSearch {
  const rest: FiltersSearch = { ...search }
  delete rest.q
  delete rest.sel
  delete rest.v
  return nextSearch(rest)
}

function comparable(search: FiltersSearch): string {
  const base = viewSearch(search)
  const rest: Record<string, unknown> = { ...base }
  for (const key of FACET_KEYS) delete rest[key]
  if (rest.sort === defaultSort(base)) delete rest.sort
  const sel = Object.fromEntries(
    Object.entries(selectionOf(base))
      .map(([key, values]) => [key, [...values].sort()] as const)
      .sort(([a], [b]) => a.localeCompare(b)),
  )
  return JSON.stringify([Object.entries(rest).sort(([a], [b]) => a.localeCompare(b)), sel])
}

export function sameSearch(a: FiltersSearch, b: FiltersSearch): boolean {
  return comparable(a) === comparable(b)
}

export function sameDisplay(a: DisplayPrefs, b: DisplayPrefs): boolean {
  return (
    a.group === b.group &&
    [...a.hidden].sort().join() === [...b.hidden].sort().join() &&
    [...(a.cardShown ?? [])].sort().join() === [...(b.cardShown ?? [])].sort().join() &&
    [...(a.cardHidden ?? [])].sort().join() === [...(b.cardHidden ?? [])].sort().join()
  )
}

export function hasViewChanges(search: FiltersSearch): boolean {
  return (
    FACET_KEYS.some((key) => search[key]) ||
    Boolean(search.sort && search.sort !== defaultSort(search) && search.sort !== 'relevance')
  )
}

export function useSavedViews(me: string | null) {
  const [views, setViews] = useState<SavedView[]>(() => readViews(me))
  const commit = (change: (current: SavedView[]) => SavedView[]): boolean => {
    const next = change(readViews(me))
    setViews(next)
    return writeViews(me, next)
  }
  return {
    views,
    create: (
      draft: ViewDraft,
      search: FiltersSearch,
      display: DisplayPrefs,
    ): { view: SavedView; stored: boolean } => {
      const view: SavedView = {
        id: newId(),
        name: draft.name,
        description: draft.description || undefined,
        search: viewSearch(search),
        display,
      }
      return { view, stored: commit((current) => [...current, view]) }
    },
    update: (id: string, patch: Partial<Omit<SavedView, 'id'>>) =>
      commit((current) =>
        current.map((v) =>
          v.id === id
            ? {
                ...v,
                ...patch,
                search: patch.search ? viewSearch(patch.search) : v.search,
              }
            : v,
        ),
      ),
    remove: (id: string) => commit((current) => current.filter((v) => v.id !== id)),
    restore: (view: SavedView, index: number) =>
      commit((current) => {
        const next = current.filter((v) => v.id !== view.id)
        next.splice(Math.min(index, next.length), 0, view)
        return next
      }),
  }
}

const UTILITY_ICONS: Partial<Record<Place, ReactNode>> = {
  systems: <Palette aria-hidden size={14} />,
  trash: <Trash2 aria-hidden size={14} />,
}

const PLACE_PREFIX = 'place:'

export interface ArtifactViewTabsProps {
  places: readonly Place[]
  counts?: Partial<Record<Place, number>>
  utilities: readonly Place[]
  activePlace: Place | null
  activeViewId: string | null
  views: readonly SavedView[]
  changedIds: ReadonlySet<string>
  hrefFor: (place: Place) => string
  viewHref: (view: SavedView) => string
  onPlace: (place: Place) => void
  onView: (view: SavedView) => void
  onNew?: () => void
  newDisabled?: boolean
  onEdit: (view: SavedView) => void
  compact?: boolean
  narrow?: boolean
}

export function ArtifactViewTabs({
  places,
  counts,
  utilities,
  activePlace,
  activeViewId,
  views,
  changedIds,
  hrefFor,
  viewHref,
  onPlace,
  onView,
  onNew,
  newDisabled,
  onEdit,
  compact,
  narrow,
}: ArtifactViewTabsProps) {
  const tabs: ViewTab[] = [
    ...places.map((place) => ({
      id: PLACE_PREFIX + place,
      label: PLACE_TITLES[place],
      href: hrefFor(place),
      count: counts?.[place],
    })),
    ...views.map((view) => ({
      id: view.id,
      label: view.name,
      href: viewHref(view),
      saved: true,
      changed: changedIds.has(view.id),
    })),
  ]
  const links: ViewPlace[] = utilities.map((place) => ({
    id: place,
    label: PLACE_TITLES[place],
    icon: UTILITY_ICONS[place],
    href: hrefFor(place),
  }))
  const builtinOpen = activeViewId === null && activePlace !== null && places.includes(activePlace)
  const linkOpen = activeViewId === null && activePlace !== null && utilities.includes(activePlace)
  const asPlace = (id: string) =>
    [...places, ...utilities].find((p) => p === id.replace(PLACE_PREFIX, ''))
  return (
    <ViewTabs
      views={tabs}
      activeId={activeViewId ?? (builtinOpen ? PLACE_PREFIX + activePlace : null)}
      places={links}
      activePlaceId={linkOpen ? activePlace : null}
      onNew={onNew}
      newDisabled={newDisabled}
      onEdit={(id) => {
        const view = views.find((v) => v.id === id)
        if (view) onEdit(view)
      }}
      onSelect={(id) => {
        const place = asPlace(id)
        if (place) return onPlace(place)
        const view = views.find((v) => v.id === id)
        if (view) onView(view)
      }}
      compact={compact}
      narrow={narrow}
    />
  )
}

function ClassicViewActions({ actions }: { actions: ViewBarActions }) {
  return (
    <span className="tw:flex tw:shrink-0 tw:items-center tw:gap-1">
      {actions.onSave ? (
        <>
          {actions.onReset && (
            <Button type="button" variant="invisible" size="small" onClick={actions.onReset}>
              Reset
            </Button>
          )}
          <Button type="button" variant="invisible" size="small" onClick={actions.onSaveAs}>
            Save as new view
          </Button>
          <Button type="button" variant="secondary" size="small" onClick={actions.onSave}>
            Save view
          </Button>
        </>
      ) : (
        <Button type="button" variant="secondary" size="small" onClick={actions.onSaveAs}>
          Save as view
        </Button>
      )}
    </span>
  )
}

export function ClassicViewBar({
  editing,
  takenNames,
  chips,
  hasChips,
  note,
  emptyHint,
  actions,
  filter,
  tools,
  narrow,
  onCancel,
  onSubmit,
  onDelete,
  onDirtyChange,
}: ViewBarProps) {
  const actionButtons = actions?.open ? <ClassicViewActions actions={actions} /> : null
  if (!editing && !hasChips && !actionButtons) return null
  const editRow = (
    <div
      className="fbar-viewbar tw:flex tw:items-center tw:gap-3"
      style={{ padding: 'var(--space-2) var(--space-3)', minHeight: 44 }}
    >
      <div className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-wrap tw:items-center tw:gap-2">
        {hasChips && chips}
        {filter}
      </div>
      <div className="tw:flex tw:shrink-0 tw:items-center tw:gap-1">{tools}</div>
    </div>
  )
  const surface = {
    border: `1px solid ${T.border}`,
    background: editing ? T.surface : T.surfaceDim,
  }
  if (!editing) {
    const row = (
      <div
        className={
          narrow
            ? 'fbar-viewbar tw:flex tw:flex-col tw:items-start tw:gap-2'
            : 'fbar-viewbar tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-2'
        }
        style={{ padding: 'var(--space-2) var(--space-3)', minHeight: 44 }}
      >
        <div className="tw:min-w-0 tw:flex-1">
          {hasChips ? (
            chips
          ) : (
            <span className="tw:text-sm" style={{ color: T.textMuted }}>
              {note ?? emptyHint}
            </span>
          )}
        </div>
        {actionButtons}
      </div>
    )
    return (
      <div className="tw:mb-4 tw:overflow-hidden tw:rounded-lg" style={surface}>
        {row}
      </div>
    )
  }
  return (
    <section
      aria-label={editing.mode === 'create' ? 'New view' : 'Edit view'}
      className="tw:mb-4 tw:rounded-lg"
      style={surface}
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || !event.currentTarget.contains(event.target as Node)) return
        if ((event.target as HTMLElement).closest('[role="dialog"], [role="menu"]')) return
        event.stopPropagation()
        onCancel()
      }}
    >
      <ViewHeader
        key={editing.mode === 'edit' ? editing.view.id : 'new'}
        editing={editing}
        takenNames={takenNames}
        narrow={narrow}
        note={note}
        onCancel={onCancel}
        onSubmit={onSubmit}
        onDelete={onDelete}
        onDirtyChange={onDirtyChange}
      />

      <div
        style={{
          borderTop: `1px solid ${T.border}`,
          background: T.surfaceDim,
          borderBottomLeftRadius: 'inherit',
          borderBottomRightRadius: 'inherit',
        }}
      >
        {editRow}
      </div>
    </section>
  )
}

function ViewHeader({
  editing,
  takenNames,
  narrow,
  note,
  onCancel,
  onSubmit,
  onDelete,
  onDirtyChange,
}: {
  editing: ViewBarEditing
  takenNames: readonly string[]
  narrow: boolean
  note: string | null
  onCancel: () => void
  onSubmit: (draft: ViewDraft) => void
  onDelete?: () => void
  onDirtyChange?: (dirty: boolean) => void
}) {
  const initial = editing.mode === 'edit' ? editing.view : { name: '', description: undefined }
  const [name, setName] = useState(initial.name)
  const [description, setDescription] = useState(initial.description ?? '')
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [confirmDiscard, setConfirmDiscard] = useState(false)
  const trimmed = name.trim()
  const dirty =
    trimmed !== initial.name.trim() || description.trim() !== (initial.description ?? '').trim()
  useEffect(() => {
    onDirtyChange?.(dirty)
  }, [dirty, onDirtyChange])
  useEffect(() => () => onDirtyChange?.(false), [onDirtyChange])
  const clash =
    trimmed !== '' && trimmed.toLowerCase() !== initial.name.trim().toLowerCase()
      ? takenNames.find((n) => n.trim().toLowerCase() === trimmed.toLowerCase())
      : undefined
  const taken = clash !== undefined
  return (
    <form
      aria-label="View name and description"
      className={narrow ? 'tw:flex tw:flex-col tw:gap-2' : 'tw:flex tw:items-start tw:gap-3'}
      style={{ padding: 'var(--space-3) var(--space-3) var(--space-2)' }}
      onSubmit={(event) => {
        event.preventDefault()
        if (trimmed && !taken)
          onSubmit({ name: trimmed, description: description.trim() || undefined })
      }}
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || !dirty) return
        if ((event.target as HTMLElement).closest('[role="dialog"], [role="menu"]')) return
        event.stopPropagation()
        setConfirmDiscard(true)
      }}
    >
      <LeaveGuard dirty={dirty} samePage />
      <span
        aria-hidden
        hidden={narrow}
        className="tw:mt-1 tw:flex tw:size-8 tw:shrink-0 tw:items-center tw:justify-center tw:rounded-md"
        style={{ background: T.surfaceDim, color: T.textMuted }}
      >
        <Layers size={16} />
      </span>
      <div className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col tw:gap-2">
        <TextInput
          aria-label="View name"
          placeholder="Name this view"
          autoFocus
          maxLength={MAX_VIEW_NAME}
          value={name}
          onValueChange={setName}
        />
        {name.length >= MAX_VIEW_NAME - 10 && (
          <span className="tw:text-xs" style={{ color: T.textMuted }} aria-live="polite">
            {name.length} of {MAX_VIEW_NAME} characters
          </span>
        )}
        <TextInput
          aria-label="Description"
          placeholder="Add a description (optional)"
          maxLength={MAX_VIEW_DESCRIPTION}
          value={description}
          onValueChange={setDescription}
        />
        {note && (
          <span className="tw:text-xs" style={{ color: T.textMuted }}>
            {note}
          </span>
        )}
        {taken && (
          <FormGroup>
            <FormGroup.Error role="alert">
              You already have a view called “{clash}”.
            </FormGroup.Error>
          </FormGroup>
        )}
      </div>
      <span
        className={
          narrow
            ? 'tw:flex tw:w-full tw:flex-wrap tw:items-center tw:justify-end tw:gap-1'
            : 'tw:flex tw:shrink-0 tw:items-center tw:gap-1'
        }
      >
        {onDelete && (
          <Button
            type="button"
            variant="invisible"
            size="small"
            onClick={() => setConfirmDelete(true)}
          >
            Delete view
          </Button>
        )}
        <Button type="button" variant="invisible" size="small" onClick={onCancel}>
          Cancel
        </Button>
        <Button
          type="submit"
          variant="primary"
          size="small"
          disabledReason={
            !trimmed ? 'Enter a name.' : taken ? 'A view with this name already exists.' : undefined
          }
        >
          {editing.mode === 'create' ? 'Create view' : 'Save view'}
        </Button>
      </span>
      {onDelete && (
        <ConfirmAction
          open={confirmDelete}
          title="Delete this view?"
          body={`“${initial.name}” goes away from your views. The artifacts in it are not affected.`}
          confirmLabel="Delete view"
          busy={false}
          onCancel={() => setConfirmDelete(false)}
          onConfirm={() => {
            setConfirmDelete(false)
            onDelete()
          }}
        />
      )}
      <ConfirmAction
        open={confirmDiscard}
        title="Discard your changes to this view?"
        body="The name and description you typed are lost."
        confirmLabel="Discard"
        cancelLabel="Keep editing"
        busy={false}
        onCancel={() => setConfirmDiscard(false)}
        onConfirm={() => {
          setConfirmDiscard(false)
          onCancel()
        }}
      />
    </form>
  )
}
