import { useContext, type Dispatch, type ReactNode, type SetStateAction } from 'react'
import { IndexLayoutContext } from './indexLayout'
import type { ViewBarEditing } from './ViewBar'
import type { ViewDraft } from './savedViews'
import { ViewTabs, type ViewPlace, type ViewTab } from './ViewTabs'

export interface IndexViewTab {
  id: string
  label: string
  /** The page title while this tab is active, when it differs from the tab's
      label ("Library" over an "All" tab). */
  title?: string
  lede?: string
  count?: number
  href: string
}

export interface IndexViewPlace extends ViewPlace {
  lede?: string
}

export interface IndexSavedView {
  id: string
  name: string
  description?: string
  lede?: string
  href: string
}

export interface IndexViewsSaved {
  views: readonly IndexSavedView[]
  changedIds?: ReadonlySet<string>
  changed: boolean
  note?: string | null | ((_editor: ViewEditor) => string | null)
  onCreate: (draft: ViewDraft) => void
  onUpdate: (id: string, draft?: ViewDraft) => void
  onReset?: () => void
  onDelete?: (id: string) => void
}

export interface IndexViewsModel {
  tabs: readonly IndexViewTab[]
  places?: readonly IndexViewPlace[]
  activeId: string | null
  activePlaceId?: string | null
  saved?: IndexViewsSaved
  notice?: ReactNode
  onSelect: (id: string, kind: 'view' | 'place') => void
  canSave?: boolean
}

export type ViewEditor = ViewBarEditing | null
export type SetViewEditor = Dispatch<SetStateAction<ViewEditor>>

export interface ViewsHeading {
  title?: string
  lede?: string
  tooltip?: string
}

export function viewsHeading(model: IndexViewsModel): ViewsHeading {
  const saved = model.saved?.views.find((v) => v.id === model.activeId)
  if (saved)
    return {
      title: saved.name,
      lede: saved.description ?? saved.lede,
      tooltip: saved.description,
    }
  const tab = model.tabs.find((t) => t.id === model.activeId)
  if (tab) return { title: tab.title ?? tab.label, lede: tab.lede }
  const place = model.places?.find((p) => p.id === model.activePlaceId)
  return place ? { title: place.label, lede: place.lede } : {}
}

export function focusActiveTab() {
  window.setTimeout(() => {
    document.querySelector<HTMLElement>('nav[aria-label="Views"] [aria-current="page"]')?.focus()
  }, 0)
}

export function IndexViewTabs({
  model,
  setEditor,
}: {
  model: IndexViewsModel
  setEditor: SetViewEditor
}) {
  const layout = useContext(IndexLayoutContext)
  const { saved } = model
  const changed = saved?.changedIds
  const views: ViewTab[] = [
    ...model.tabs.map((t) => ({
      id: t.id,
      label: t.label,
      count: t.count,
      href: t.href,
      changed: changed?.has(t.id),
    })),
    ...(saved?.views ?? []).map((v) => ({
      id: v.id,
      label: v.name,
      href: v.href,
      saved: true,
      changed: changed?.has(v.id),
    })),
  ]
  const canNew = Boolean(saved) && model.canSave !== false
  return (
    <ViewTabs
      views={views}
      activeId={model.activeId}
      places={model.places}
      activePlaceId={model.activePlaceId}
      compact={layout.compact}
      narrow={layout.narrow}
      onNew={canNew ? () => setEditor({ mode: 'create' }) : undefined}
      onEdit={
        saved
          ? (id) => {
              const view = saved.views.find((v) => v.id === id)
              if (view)
                setEditor({
                  mode: 'edit',
                  view: { id: view.id, name: view.name, description: view.description },
                })
            }
          : undefined
      }
      onSelect={(id, kind) => {
        setEditor(null)
        model.onSelect(id, kind)
      }}
    />
  )
}
