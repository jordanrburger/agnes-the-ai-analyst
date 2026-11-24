import type { DataAppRow } from './types'

export const HOSTED = 'Hosted'
export const LINKED = 'Linked'
export const HOSTING_WORDS: Record<string, string> = { [HOSTED]: 'In Agnes', [LINKED]: 'External' }
export const HOSTING_HINTS: Record<string, string> = {
  [HOSTED]: 'Agnes runs this app next to your data',
  [LINKED]: 'Runs somewhere else and opens at its own address',
}
export const HOSTING_LABEL = 'Where it runs'
export const hostingWord = (value: string): string => HOSTING_WORDS[value] ?? value
export const SERVICE_APP = 'Service app'
export const NOT_SERVICE_APP = 'Not a service app'

export const VIEW_IDS = ['all', 'mine', 'shared', 'instance'] as const
export type ViewId = (typeof VIEW_IDS)[number]

export const SORT_IDS = ['deployed', 'name', 'created'] as const
export type SortId = (typeof SORT_IDS)[number]

export interface AppsSearch {
  view?: Exclude<ViewId, 'all'>
  q?: string
  state?: string
  type?: string
  hosting?: string
  sort?: Exclude<SortId, 'deployed'>
  sel?: string
}

export const VIEW_LABELS: Record<ViewId, string> = {
  all: 'All',
  mine: 'Mine',
  shared: 'Shared with me',
  instance: 'All on instance',
}

export const VIEW_DESCRIPTIONS: Record<ViewId, string> = {
  all: 'Everything you can open: yours, and what others shared with you or with everyone.',
  mine: 'Apps you own or collaborate on, including the ones your agents built for you.',
  shared: 'Apps sent to you or to one of your groups.',
  instance: 'Every app on this instance, including ones you see only because you are an admin.',
}

export const SORT_LABELS: Record<SortId, string> = {
  deployed: 'Last deployed',
  name: 'Name',
  created: 'Created',
}

const LEGACY_VIEWS: Record<string, Partial<AppsSearch>> = {
  hosted: { hosting: HOSTED },
  linked: { hosting: LINKED },
  service: { type: SERVICE_APP },
}

export function validateAppsSearch(raw: Record<string, unknown>): AppsSearch {
  const text = (value: unknown) => (typeof value === 'string' && value !== '' ? value : undefined)
  const view = VIEW_IDS.find((id): id is Exclude<ViewId, 'all'> => id !== 'all' && id === raw.view)
  const legacy = typeof raw.view === 'string' ? LEGACY_VIEWS[raw.view] : undefined
  const sort = raw.sort === 'name' || raw.sort === 'created' ? raw.sort : undefined
  const q = text(raw.q)
  const state = text(raw.state)
  const type = legacy?.type ?? text(raw.type)
  const hosting = text(raw.hosting) ?? legacy?.hosting
  const sel = text(raw.sel)
  return {
    ...(view && { view }),
    ...(q && { q }),
    ...(state && { state }),
    ...(type && { type }),
    ...(hosting && { hosting }),
    ...(sort && { sort }),
    ...(sel && { sel }),
  }
}

export function inView(view: ViewId, row: DataAppRow, userId: string): boolean {
  const collaborates = row.my_role === 'collaborator'
  if (view === 'mine') return row.owner_user_id === userId || collaborates
  if (view === 'shared') return row.sent_to_me === true
  if (view === 'instance') return true
  return row.visible_as_admin !== true
}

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
