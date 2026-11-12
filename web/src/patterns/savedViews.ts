import { useRef, useState } from 'react'

export interface SavedView<S, D> {
  id: string
  name: string
  description?: string
  search: S
  display: D
}

export type ViewDraft = Pick<SavedView<unknown, unknown>, 'name' | 'description'>

export const MAX_VIEW_NAME = 60
export const MAX_VIEW_DESCRIPTION = 200

export interface SavedViewsConfig<S, D> {
  storageKey: string
  parse: (item: { search: unknown; display: unknown }) => { search: S; display: D } | null
  serialize?: (view: SavedView<S, D>) => unknown
  viewSearch: (search: S) => S
}

function newId(): string {
  return `v${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`
}

function readViews<S, D>(config: SavedViewsConfig<S, D>): SavedView<S, D>[] {
  try {
    const raw = window.localStorage.getItem(config.storageKey)
    const parsed: unknown = raw ? JSON.parse(raw) : []
    if (!Array.isArray(parsed)) return []
    return parsed.flatMap((item) => {
      if (!item || typeof item !== 'object') return []
      const view = item as Partial<SavedView<unknown, unknown>>
      if (typeof view.id !== 'string' || typeof view.name !== 'string') return []
      const body = config.parse({ search: view.search, display: view.display })
      if (!body) return []
      return [
        {
          id: view.id,
          name: view.name,
          description: typeof view.description === 'string' ? view.description : undefined,
          ...body,
        },
      ]
    })
  } catch {
    return []
  }
}

function writeViews<S, D>(
  config: SavedViewsConfig<S, D>,
  views: readonly SavedView<S, D>[],
): boolean {
  try {
    window.localStorage.setItem(
      config.storageKey,
      JSON.stringify(views.map((view) => config.serialize?.(view) ?? view)),
    )
    return true
  } catch {
    return false
  }
}

export function useSavedViews<S, D>(config: SavedViewsConfig<S, D>) {
  const [views, setViews] = useState<SavedView<S, D>[]>(() => readViews(config))
  const unsaved = useRef<SavedView<S, D>[] | null>(null)
  const commit = (change: (current: SavedView<S, D>[]) => SavedView<S, D>[]): boolean => {
    const next = change(unsaved.current ?? readViews(config))
    setViews(next)
    const stored = writeViews(config, next)
    unsaved.current = stored ? null : next
    return stored
  }
  return {
    views,
    create: (
      draft: ViewDraft,
      search: S,
      display: D,
    ): { view: SavedView<S, D>; stored: boolean } => {
      const view: SavedView<S, D> = {
        id: newId(),
        name: draft.name,
        description: draft.description || undefined,
        search: config.viewSearch(search),
        display,
      }
      return { view, stored: commit((current) => [...current, view]) }
    },
    update: (id: string, patch: Partial<Omit<SavedView<S, D>, 'id'>>) =>
      commit((current) =>
        current.map((v) =>
          v.id === id
            ? {
                ...v,
                ...patch,
                search: patch.search ? config.viewSearch(patch.search) : v.search,
              }
            : v,
        ),
      ),
    remove: (id: string) => commit((current) => current.filter((v) => v.id !== id)),
    restore: (view: SavedView<S, D>, index: number) =>
      commit((current) => {
        const next = current.filter((v) => v.id !== view.id)
        next.splice(Math.min(index, next.length), 0, view)
        return next
      }),
  }
}

export interface ViewDraftsConfig<S, D> {
  views: readonly SavedView<S, D>[]
  activeId: string | undefined
  search: S
  baseDisplay: D
  onBaseDisplay: (next: D) => void
  viewSearch: (search: S) => S
  sameSearch: (a: S, b: S) => boolean
  sameDisplay: (a: D, b: D) => boolean
  defaultChanged: (search: S, display: D) => boolean
}

export function useViewDrafts<S, D>({
  views,
  activeId,
  search,
  baseDisplay,
  onBaseDisplay,
  viewSearch,
  sameSearch,
  sameDisplay,
  defaultChanged,
}: ViewDraftsConfig<S, D>) {
  const [drafts, setDrafts] = useState<Record<string, { search?: S; display?: D }>>({})
  const activeView = activeId ? views.find((v) => v.id === activeId) : undefined
  const display = activeView ? (drafts[activeView.id]?.display ?? activeView.display) : baseDisplay
  const setDisplay = (next: D) =>
    activeView
      ? setDrafts((d) => ({ ...d, [activeView.id]: { ...d[activeView.id], display: next } }))
      : onBaseDisplay(next)
  const clearDraft = (id: string | undefined) => {
    if (!id) return
    setDrafts((d) => {
      if (!(id in d)) return d
      const next = { ...d }
      delete next[id]
      return next
    })
  }
  const viewChanged = activeView
    ? !sameSearch(search, activeView.search) || !sameDisplay(display, activeView.display)
    : defaultChanged(search, display)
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
  return {
    activeView,
    unknownId: Boolean(activeId) && !activeView,
    display,
    setDisplay,
    viewChanged,
    changedIds,
    leaveView,
    clearDraft,
    draftSearch: (id: string): S | undefined => drafts[id]?.search,
  }
}
