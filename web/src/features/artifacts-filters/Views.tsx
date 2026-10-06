import { Button, DropdownMenu, FormGroup, TextInput, Tooltip } from '@keboola/design'
import { ChevronDown, Layers, Palette, Pencil, Plus, Trash2 } from '@keboola/design/icons'
import { useEffect, useRef, useState, type MouseEvent, type ReactNode } from 'react'
import { ConfirmAction } from '../../patterns'
import { T } from '../artifacts-preview/styles'
import { parseDisplay, type DisplayPrefs } from './Display'
import {
  FACET_KEYS,
  PLACE_TITLES,
  defaultSort,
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
      if (search.view === 'design-systems') return []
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
  return a.group === b.group && [...a.hidden].sort().join() === [...b.hidden].sort().join()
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
  hrefFor: (place: Place) => string
  viewHref: (view: SavedView) => string
  onPlace: (place: Place) => void
  onView: (view: SavedView) => void
  onNew?: () => void
  onEdit: (view: SavedView) => void
  inlineLimit: number
  compact?: boolean
  alwaysShowEdit?: boolean
}

const UTILITY_ICONS: Partial<Record<Place, ReactNode>> = {
  'design-systems': <Palette aria-hidden size={14} />,
  trash: <Trash2 aria-hidden size={14} />,
}

export function ViewTabs({
  places,
  utilities,
  activePlace,
  activeViewId,
  views,
  hrefFor,
  viewHref,
  onPlace,
  onView,
  onNew,
  onEdit,
  inlineLimit,
  compact = false,
  alwaysShowEdit = false,
}: ViewTabsProps) {
  const navRef = useRef<HTMLElement | null>(null)
  const firstInline = views.slice(0, inlineLimit)
  const activeSaved = views.find((v) => v.id === activeViewId)
  const inline =
    activeSaved && !compact && !firstInline.includes(activeSaved)
      ? [...firstInline.slice(0, Math.max(0, inlineLimit - 1)), activeSaved]
      : firstInline
  const more = views.filter((v) => !inline.includes(v))
  useEffect(() => {
    const nav = navRef.current
    const tab = nav?.querySelector<HTMLElement>('[aria-current="page"]')
    const target = tab?.parentElement && tab.parentElement !== nav ? tab.parentElement : tab
    target?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  }, [activeViewId, activePlace])
  return (
    <nav
      ref={navRef}
      aria-label="Views"
      className="tab-strip tw:items-center"
      style={{ flexWrap: 'nowrap', overflowX: 'auto', overflowY: 'hidden' }}
    >
      {places.map((place) => (
        <Tab
          key={place}
          href={hrefFor(place)}
          active={activeViewId === null && activePlace === place}
          onOpen={() => onPlace(place)}
        >
          {PLACE_TITLES[place]}
        </Tab>
      ))}
      {inline.map((view) => {
        const active = activeViewId === view.id
        return (
          <span key={view.id} className="tw:group tw:flex tw:items-center">
            <Tab
              href={viewHref(view)}
              active={active}
              icon={<Layers aria-hidden size={14} />}
              onOpen={() => onView(view)}
            >
              {view.name}
            </Tab>
            {active && (
              <Tooltip tooltip="Edit view" triggerAsChild>
                <Button
                  type="button"
                  variant="invisible"
                  size="icon-xs"
                  className={
                    alwaysShowEdit
                      ? undefined
                      : 'tw:opacity-0 tw:group-hover:opacity-100 tw:group-focus-within:opacity-100 tw:focus-visible:opacity-100'
                  }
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
      {more.length > 0 && (
        <DropdownMenu>
          <DropdownMenu.Trigger asChild>
            <Button type="button" variant="invisible" size="small">
              {activeSaved && more.includes(activeSaved) ? (
                <>
                  <Layers aria-hidden size={14} />
                  {activeSaved.name}
                </>
              ) : inline.length > 0 ? (
                `${more.length} more`
              ) : (
                `Your views (${more.length})`
              )}
              <ChevronDown aria-hidden size={14} />
            </Button>
          </DropdownMenu.Trigger>
          <DropdownMenu.Content align="start">
            {more.map((view) => (
              <DropdownMenu.Item key={view.id} onSelect={() => onView(view)}>
                <Layers aria-hidden size={14} />
                {view.name}
              </DropdownMenu.Item>
            ))}
            {activeSaved && more.includes(activeSaved) && (
              <>
                <DropdownMenu.Separator />
                <DropdownMenu.Item onSelect={() => onEdit(activeSaved)}>
                  <Pencil aria-hidden size={14} />
                  Edit this view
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
      <span aria-hidden className="tw:ml-auto" />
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
  narrow: boolean
  onCancel: () => void
  onSubmit: (draft: ViewDraft) => void
  onDelete?: () => void
}) {
  if (!editing && !hasChips && !actions) return null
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
            {!editing && note ? note : emptyHint}
          </span>
        )}
      </div>
      {editing
        ? note && (
            <span className="tw:text-xs" style={{ color: T.textMuted }}>
              {note}
            </span>
          )
        : actions}
    </div>
  )
  const surface = {
    border: `1px solid ${T.border}`,
    background: editing ? T.surface : T.surfaceDim,
  }
  if (!editing)
    return (
      <div className="tw:mb-4 tw:overflow-hidden tw:rounded-lg" style={surface}>
        {row}
      </div>
    )
  return (
    <section
      aria-label={editing.mode === 'create' ? 'New view' : 'Edit view'}
      className="tw:mb-4 tw:overflow-hidden tw:rounded-lg"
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
        onCancel={onCancel}
        onSubmit={onSubmit}
        onDelete={onDelete}
      />

      <div style={{ borderTop: `1px solid ${T.border}`, background: T.surfaceDim }}>{row}</div>
    </section>
  )
}

function ViewHeader({
  editing,
  takenNames,
  narrow,
  onCancel,
  onSubmit,
  onDelete,
}: {
  editing: ViewEditing
  takenNames: readonly string[]
  narrow: boolean
  onCancel: () => void
  onSubmit: (draft: ViewDraft) => void
  onDelete?: () => void
}) {
  const initial = editing.mode === 'edit' ? editing.view : { name: '', description: undefined }
  const [name, setName] = useState(initial.name)
  const [description, setDescription] = useState(initial.description ?? '')
  const [confirmDelete, setConfirmDelete] = useState(false)
  const trimmed = name.trim()
  const taken =
    trimmed !== '' &&
    trimmed.toLowerCase() !== initial.name.trim().toLowerCase() &&
    takenNames.some((n) => n.trim().toLowerCase() === trimmed.toLowerCase())
  return (
    <form
      aria-label="View name and description"
      onKeyDown={(event) => {
        if (confirmDelete && event.key === 'Escape') event.stopPropagation()
      }}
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
        <TextInput
          aria-label="Description"
          placeholder="Add a description (optional)"
          maxLength={MAX_VIEW_DESCRIPTION}
          value={description}
          onValueChange={setDescription}
        />
        {taken && (
          <FormGroup>
            <FormGroup.Error role="alert">
              You already have a view called “{trimmed}”.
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
