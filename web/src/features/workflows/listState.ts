import { ORDERINGS } from './columns'
import type { Viewer, WorkflowListItem } from './types'

export const VIEW_IDS = ['all', 'mine', 'shared'] as const
export type ViewId = (typeof VIEW_IDS)[number]

export const VIEW_LABELS: Record<ViewId, string> = {
  all: 'All',
  mine: 'Mine',
  shared: 'Shared with me',
}

export const VIEW_DESCRIPTIONS: Record<ViewId, string> = {
  all: 'Every workflow you can open: yours, and the ones others shared with you.',
  mine: 'Workflows you own.',
  shared: 'Workflows someone else owns and shared with you or one of your groups.',
}

export interface WorkflowsSearch {
  view?: Exclude<ViewId, 'all'> | 'service'
  q?: string
  state?: string
  run?: string
  starts?: string
  owner?: string
  sort?: string
  layout?: 'list'
  sel?: string
  space?: string
}

function text(value: unknown): string | undefined {
  return typeof value === 'string' && value !== '' ? value : undefined
}

export function validateWorkflowsSearch(raw: Record<string, unknown>): WorkflowsSearch {
  const view =
    raw.view === 'service'
      ? ('service' as const)
      : VIEW_IDS.find((id): id is Exclude<ViewId, 'all'> => id !== 'all' && id === raw.view)
  const sort = text(raw.sort)
  return {
    ...(view && { view }),
    ...(text(raw.q) && { q: text(raw.q) }),
    ...(text(raw.state) && { state: text(raw.state) }),
    ...(text(raw.run) && { run: text(raw.run) }),
    ...(text(raw.starts) && { starts: text(raw.starts) }),
    ...(text(raw.owner) && { owner: text(raw.owner) }),
    ...(sort && ORDERINGS.some((o) => o.id === sort) && sort !== 'updated' && { sort }),
    ...(raw.layout === 'list' && { layout: 'list' as const }),
    ...(text(raw.sel) && { sel: text(raw.sel) }),
    ...(text(raw.space) && { space: text(raw.space) }),
  }
}

export function inView(view: ViewId, row: WorkflowListItem, viewer: Viewer): boolean {
  const mine = viewer.id !== null && row.owner_user_id === viewer.id
  if (view === 'mine') return mine
  if (view === 'shared') return !mine && Boolean(row.owner_user_id)
  return true
}

export function splitList(value: string | undefined): string[] {
  return value ? value.split(',').filter(Boolean) : []
}

export function activeView(search: WorkflowsSearch): ViewId {
  return search.view === 'mine' || search.view === 'shared' ? search.view : 'all'
}
