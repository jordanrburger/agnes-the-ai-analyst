import { Palette, Trash2 } from '@keboola/design/icons'
import { useState, type ReactNode } from 'react'
import { ViewTabs, type ViewPlace, type ViewTab } from '../../patterns'
import { parseDisplay, storedDisplay, type DisplayPrefs } from './Display'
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
    [...(a.cardShown ?? [])].sort().join() === [...(b.cardShown ?? [])].sort().join()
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
