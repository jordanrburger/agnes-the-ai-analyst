import type { DataAppRow } from './types'

export const VIEW_IDS = ['all', 'mine', 'shared', 'hosted', 'linked', 'service'] as const
export type ViewId = (typeof VIEW_IDS)[number]

export const SORT_IDS = ['deployed', 'name', 'created'] as const
export type SortId = (typeof SORT_IDS)[number]

export interface AppsSearch {
  view?: Exclude<ViewId, 'all'>
  q?: string
  state?: string
  type?: string
  sort?: Exclude<SortId, 'deployed'>
  sel?: string
}

export const VIEW_LABELS: Record<ViewId, string> = {
  all: 'All I can see',
  mine: 'My work',
  shared: 'Sent to me',
  hosted: 'Hosted',
  linked: 'Linked',
  service: 'Service apps',
}

export const VIEW_DESCRIPTIONS: Record<ViewId, string> = {
  all: 'Everything you can open: yours, and what others shared with you or with everyone.',
  mine: 'Apps you own or collaborate on, including the ones your agents built for you.',
  shared: 'Apps sent to you or to one of your groups.',
  hosted: 'Apps Agnes runs for you, next to your data.',
  linked: 'Apps that run somewhere else and are listed here with a link.',
  service: 'Hosted apps an admin runs as a service account, such as a nightly sync.',
}

export const SORT_LABELS: Record<SortId, string> = {
  deployed: 'Last deployed',
  name: 'Name',
  created: 'Created',
}

export function validateAppsSearch(raw: Record<string, unknown>): AppsSearch {
  const text = (value: unknown) => (typeof value === 'string' && value !== '' ? value : undefined)
  const view = VIEW_IDS.find((id): id is Exclude<ViewId, 'all'> => id !== 'all' && id === raw.view)
  const sort = raw.sort === 'name' || raw.sort === 'created' ? raw.sort : undefined
  const q = text(raw.q)
  const state = text(raw.state)
  const type = text(raw.type)
  const sel = text(raw.sel)
  return {
    ...(view && { view }),
    ...(q && { q }),
    ...(state && { state }),
    ...(type && { type }),
    ...(sort && { sort }),
    ...(sel && { sel }),
  }
}

export function inView(view: ViewId, row: DataAppRow, userId: string): boolean {
  const collaborates = row.my_role === 'collaborator'
  if (view === 'mine') return row.owner_user_id === userId || collaborates
  if (view === 'shared') {
    return row.owner_user_id !== userId && !collaborates && row.visible_as_admin !== true
  }
  if (view === 'hosted') return row.kind === 'hosted'
  if (view === 'linked') return row.kind === 'linked'
  if (view === 'service') return row.service_account != null
  return true
}

export const SERVICE_APP = 'Service app'
export const NOT_SERVICE_APP = 'Not a service app'

export function appType(row: DataAppRow): string {
  return row.service_account ? SERVICE_APP : NOT_SERVICE_APP
}

export function sortApps(rows: DataAppRow[], sort: SortId): DataAppRow[] {
  const copy = [...rows]
  if (sort === 'name') return copy.sort((a, b) => a.name.localeCompare(b.name))
  const key = (row: DataAppRow) => (sort === 'created' ? row.created_at : row.last_deploy_at) ?? ''
  return copy.sort((a, b) => key(b).localeCompare(key(a)) || a.name.localeCompare(b.name))
}

export function splitList(value: string | undefined): string[] {
  return value ? value.split(',').filter(Boolean) : []
}
