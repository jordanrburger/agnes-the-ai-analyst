import { Button, DropdownMenu, FormGroup, TextInput, Tooltip } from '@keboola/design'
import {
  BookText,
  Check,
  ChevronDown,
  Layers,
  Palette,
  Pencil,
  Plus,
  Trash2,
} from '@keboola/design/icons'
import { useLayoutEffect, useRef, useState, type MouseEvent, type ReactNode } from 'react'
import { ConfirmAction } from '../../patterns'
import { T } from '../artifacts-preview/styles'
import { layoutOf, parseDisplay, type DisplayPrefs } from './Display'
import {
  FACET_KEYS,
  PLACE_TITLES,
  defaultSort,
  isLibraryView,
  nextSearch,
  selectionOf,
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

export const MAX_VIEW_NAME = 60
export const MAX_VIEW_DESCRIPTION = 200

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
      if (isLibraryView(search.view)) return []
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
    window.localStorage.setItem(storageKey(me), JSON.stringify(views))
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
    layoutOf(a) === layoutOf(b) &&
    [...a.hidden].sort().join() === [...b.hidden].sort().join()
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

function isPlainClick(event: MouseEvent<HTMLAnchorElement>): boolean {
  return !(
    event.defaultPrevented ||
    event.metaKey ||
    event.ctrlKey ||
    event.shiftKey ||
    event.altKey ||
    event.button !== 0
  )
}

function Tab({
  href,
  active,
  icon,
  label,
  children,
  onOpen,
}: {
  href: string
  active: boolean
  icon?: ReactNode
  label?: string
  children?: ReactNode
  onOpen: () => void
}) {
  return (
    <a
      href={href}
      aria-label={label}
      title={label}
      className={active ? 'tab-strip__item is-active' : 'tab-strip__item'}
      aria-current={active ? 'page' : undefined}
      onClick={(event) => {
        if (!isPlainClick(event)) return
        event.preventDefault()
        onOpen()
      }}
    >
      {icon}
      {children}
    </a>
  )
}

export interface ViewTabsProps {
  places: readonly Place[]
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
  onEdit: (view: SavedView) => void
  compact?: boolean
  narrow?: boolean
}

const UTILITY_ICONS: Partial<Record<Place, ReactNode>> = {
  'design-systems': <Palette aria-hidden size={14} />,
  'content-systems': <BookText aria-hidden size={14} />,
  trash: <Trash2 aria-hidden size={14} />,
}

function ChangedDot({ name }: { name: string }) {
  return (
    <span
      role="img"
      aria-label={`${name} has unsaved changes`}
      className="tw:inline-block tw:size-1.5 tw:shrink-0 tw:rounded-full"
      style={{ background: T.primary }}
    />
  )
}

function ViewLabel({ view, changed }: { view: SavedView; changed: boolean }) {
  return (
    <>
      <span className="tw:max-w-40 tw:truncate" title={view.name}>
        {view.name}
      </span>
      {changed && <ChangedDot name={view.name} />}
    </>
  )
}

function useFit(
  container: { current: HTMLElement | null },
  measure: { current: HTMLElement | null },
  builtinCount: number,
  key: string,
): { builtins: number; views: number } {
  const [fit, setFit] = useState({ builtins: builtinCount, views: 0 })
  useLayoutEffect(() => {
    const box = container.current
    const ruler = measure.current
    if (!box || !ruler) return
    const compute = () => {
      const widths = Array.from(ruler.children).map((el) => (el as HTMLElement).offsetWidth)
      if (box.clientWidth === 0) {
        setFit({ builtins: builtinCount, views: widths.length - builtinCount })
        return
      }
      let room = box.clientWidth - 4
      let builtins = 0
      let views = 0
      for (const [i, width] of widths.entries()) {
        if (width > room) break
        room -= width
        if (i < builtinCount) builtins += 1
        else views += 1
      }
      setFit((prev) =>
        prev.builtins === builtins && prev.views === views ? prev : { builtins, views },
      )
    }
    compute()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(compute)
    observer.observe(box)
    return () => observer.disconnect()
  }, [container, measure, builtinCount, key])
  return fit
}

export function ViewTabs({
  places,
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
  onEdit,
  compact = false,
  narrow = false,
}: ViewTabsProps) {
  const boxRef = useRef<HTMLDivElement | null>(null)
  const rulerRef = useRef<HTMLDivElement | null>(null)
  const fit = useFit(
    boxRef,
    rulerRef,
    places.length,
    places.join('|') +
      views.map((v) => `${v.id}:${v.name}:${changedIds.has(v.id)}`).join('|') +
      String(compact),
  )
  const activeSaved = views.find((v) => v.id === activeViewId)
  const firstPlaces = places.slice(0, fit.builtins)
  const activeBuiltin = activeViewId === null ? activePlace : null
  const shownPlaces =
    activeBuiltin && places.includes(activeBuiltin) && !firstPlaces.includes(activeBuiltin)
      ? [...firstPlaces.slice(0, Math.max(0, firstPlaces.length - 1)), activeBuiltin]
      : firstPlaces
  const hiddenPlaces = places.filter((p) => !shownPlaces.includes(p))
  const inline = compact || hiddenPlaces.length > 0 ? [] : views.slice(0, fit.views)
  const more = views.filter((v) => !inline.includes(v))
  const activeInMore = activeSaved !== undefined && more.includes(activeSaved)
  const menuCount = hiddenPlaces.length + more.length

  if (narrow) {
    const current = activeSaved?.name ?? (activePlace ? PLACE_TITLES[activePlace] : 'Views')
    return (
      <nav aria-label="Views" className="tw:mb-4 tw:flex tw:items-center tw:gap-2">
        <DropdownMenu>
          <DropdownMenu.Trigger asChild>
            <Button type="button" variant="outline" size="small" aria-label={`View: ${current}`}>
              {activeSaved ? <Layers aria-hidden size={14} /> : null}
              <span className="tw:max-w-56 tw:truncate">{current}</span>
              {activeSaved && changedIds.has(activeSaved.id) && <ChangedDot name={current} />}
              <ChevronDown aria-hidden size={14} />
            </Button>
          </DropdownMenu.Trigger>
          <DropdownMenu.Content align="start">
            {places.map((place) => (
              <DropdownMenu.Item key={place} onSelect={() => onPlace(place)}>
                {PLACE_TITLES[place]}
                {!activeSaved && activePlace === place && <Check aria-hidden size={14} />}
              </DropdownMenu.Item>
            ))}
            {views.length > 0 && <DropdownMenu.Separator />}
            {views.map((view) => (
              <DropdownMenu.Item key={view.id} onSelect={() => onView(view)}>
                <Layers aria-hidden size={14} />
                <ViewLabel view={view} changed={changedIds.has(view.id)} />
                {view.id === activeViewId && <Check aria-hidden size={14} />}
              </DropdownMenu.Item>
            ))}
            <DropdownMenu.Separator />
            {utilities.map((place) => (
              <DropdownMenu.Item key={place} onSelect={() => onPlace(place)}>
                {UTILITY_ICONS[place]}
                {PLACE_TITLES[place]}
                {!activeSaved && activePlace === place && <Check aria-hidden size={14} />}
              </DropdownMenu.Item>
            ))}
          </DropdownMenu.Content>
        </DropdownMenu>
        {activeSaved && (
          <Button
            type="button"
            variant="invisible"
            size="small"
            aria-label={`Edit view ${activeSaved.name}`}
            onClick={() => onEdit(activeSaved)}
          >
            <Pencil aria-hidden size={14} />
          </Button>
        )}
        {onNew && (
          <Button type="button" variant="invisible" size="small" onClick={onNew}>
            <Plus aria-hidden size={14} />
            New view
          </Button>
        )}
      </nav>
    )
  }

  return (
    <nav
      aria-label="Views"
      className="tab-strip tw:relative tw:items-center"
      style={{ flexWrap: 'nowrap' }}
    >
      <div ref={boxRef} className="tw:flex tw:min-w-0 tw:flex-1 tw:items-center tw:overflow-hidden">
        {shownPlaces.map((place) => (
          <span key={place} className="tw:flex tw:shrink-0">
            <Tab
              href={hrefFor(place)}
              active={activeViewId === null && activePlace === place}
              onOpen={() => onPlace(place)}
            >
              {PLACE_TITLES[place]}
            </Tab>
          </span>
        ))}
        {inline.map((view) => {
          const active = activeViewId === view.id
          return (
            <span key={view.id} className="tw:group tw:flex tw:shrink-0 tw:items-center">
              <Tab
                href={viewHref(view)}
                active={active}
                icon={<Layers aria-hidden size={14} />}
                onOpen={() => onView(view)}
              >
                <ViewLabel view={view} changed={changedIds.has(view.id)} />
              </Tab>
              {active && (
                <Tooltip tooltip="Edit view" triggerAsChild>
                  <Button
                    type="button"
                    variant="invisible"
                    size="icon-xs"
                    className="tw:opacity-0 tw:group-hover:opacity-100 tw:group-focus-within:opacity-100 tw:focus-visible:opacity-100"
                    aria-label={`Edit view ${view.name}`}
                    onClick={() => onEdit(view)}
                  >
                    <Pencil aria-hidden className="tw:size-3" />
                  </Button>
                </Tooltip>
              )}
            </span>
          )
        })}
      </div>
      <div className="tw:flex tw:shrink-0 tw:items-center">
        {menuCount > 0 && (
          <DropdownMenu>
            <DropdownMenu.Trigger asChild>
              <Button
                type="button"
                variant="invisible"
                size="small"
                aria-label={
                  activeInMore
                    ? `More views (${menuCount}), including the open view ${activeSaved.name}`
                    : `More views (${menuCount})`
                }
                style={activeInMore ? { color: T.primary } : undefined}
              >
                {activeInMore && <Layers aria-hidden size={14} />}
                {inline.length > 0 || shownPlaces.length > 0
                  ? `${menuCount} more`
                  : `Views (${menuCount})`}
                {activeInMore && changedIds.has(activeSaved.id) && (
                  <ChangedDot name={activeSaved.name} />
                )}
                <ChevronDown aria-hidden size={14} />
              </Button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Content align="start">
              {hiddenPlaces.map((place) => (
                <DropdownMenu.Item key={place} onSelect={() => onPlace(place)}>
                  {PLACE_TITLES[place]}
                </DropdownMenu.Item>
              ))}
              {hiddenPlaces.length > 0 && more.length > 0 && <DropdownMenu.Separator />}
              {more.map((view) => (
                <DropdownMenu.Item key={view.id} onSelect={() => onView(view)}>
                  <Layers aria-hidden size={14} />
                  <ViewLabel view={view} changed={changedIds.has(view.id)} />
                  {view.id === activeViewId && <Check aria-hidden size={14} />}
                </DropdownMenu.Item>
              ))}
              {activeInMore && (
                <>
                  <DropdownMenu.Separator />
                  <DropdownMenu.Item onSelect={() => onEdit(activeSaved)}>
                    <Pencil aria-hidden size={14} />
                    Edit “{activeSaved.name}”
                  </DropdownMenu.Item>
                </>
              )}
            </DropdownMenu.Content>
          </DropdownMenu>
        )}
        {onNew && (
          <Tooltip tooltip="New view from the current filters" triggerAsChild>
            <Button
              type="button"
              variant="invisible"
              size="small"
              aria-label="New view"
              onClick={onNew}
            >
              <Plus aria-hidden size={16} />
            </Button>
          </Tooltip>
        )}
        <span
          aria-hidden
          className="tw:mx-2 tw:h-5"
          style={{ borderLeft: `1px solid ${T.border}` }}
        />
        {utilities.map((place) => (
          <Tab
            key={place}
            href={hrefFor(place)}
            active={activeViewId === null && activePlace === place}
            icon={UTILITY_ICONS[place]}
            label={compact ? PLACE_TITLES[place] : undefined}
            onOpen={() => onPlace(place)}
          >
            {compact ? null : PLACE_TITLES[place]}
          </Tab>
        ))}
      </div>
      <div
        aria-hidden
        className="tw:pointer-events-none tw:absolute tw:overflow-hidden"
        style={{ visibility: 'hidden', left: 0, top: 0, width: 0, height: 0 }}
      >
        <div ref={rulerRef} className="tw:flex" style={{ width: 'max-content' }}>
          {places.map((place) => (
            <span key={place} className="tab-strip__item">
              {PLACE_TITLES[place]}
            </span>
          ))}
          {views.map((view) => (
            <span key={view.id} className="tab-strip__item">
              <Layers size={14} />
              <ViewLabel view={view} changed={changedIds.has(view.id)} />
              <span className="tw:inline-block" style={{ width: 24 }} />
            </span>
          ))}
        </div>
      </div>
    </nav>
  )
}

export type ViewEditing = { mode: 'create' } | { mode: 'edit'; view: SavedView }

export function ViewBar({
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
}: {
  editing: ViewEditing | null
  takenNames: readonly string[]
  chips: ReactNode
  hasChips: boolean
  note: string | null
  emptyHint: string
  actions: ReactNode
  /** The Filter button. While a view is created or edited, the page toolbar
   *  steps aside and the card's own bottom row carries it, like Linear. */
  filter: ReactNode
  /** Sort and Display, shown at the end of that row while editing. */
  tools: ReactNode
  narrow: boolean
  onCancel: () => void
  onSubmit: (draft: ViewDraft) => void
  onDelete?: () => void
}) {
  if (!editing && !hasChips && !actions) return null
  // The view's conditions: its chips, then "+" to add one, and the view's
  // own options (sort, display) as icons at the end. One line where it fits,
  // so the row reads as a definition rather than a second toolbar.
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
        {actions}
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
      />

      {/* No overflow clipping on the card: the Filter menu opens out of this
          row, and a clipping card would cut it off and scroll its header away
          when the menu takes focus. The row rounds its own corners instead. */}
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
}: {
  editing: ViewEditing
  takenNames: readonly string[]
  narrow: boolean
  /** What the view starts from and keeps besides its filters ("Starts from
   *  All I can see · Sorted by title"), under the fields that name it. */
  note: string | null
  onCancel: () => void
  onSubmit: (draft: ViewDraft) => void
  onDelete?: () => void
}) {
  const initial = editing.mode === 'edit' ? editing.view : { name: '', description: undefined }
  const [name, setName] = useState(initial.name)
  const [description, setDescription] = useState(initial.description ?? '')
  const [confirmDelete, setConfirmDelete] = useState(false)
  const trimmed = name.trim()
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
    >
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
        <Button type="submit" variant="primary" size="small" disabled={!trimmed || taken}>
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
    </form>
  )
}
