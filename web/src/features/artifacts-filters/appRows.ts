import type { StatusTone } from '../../patterns/statusWords'
import type { DataAppRow } from '../data-apps-index/types'
import type { Place, Sort } from './state'
import type { ArtifactRowData } from './types'

export const PAGE = 'Page'
export const APP = 'App'
export const KINDS = [PAGE, APP] as const
export const NOT_PUBLISHED = 'Not published yet'
export const KIND_HINTS = {
  [PAGE]: 'Page: something to read, comment on and present.',
  [APP]: 'App: a tool you use, like a planner, form or explorer.',
} as const

const APP_PREFIX = 'app:'
const ACCESS = { private: 'only_owner', shared: 'selected', workspace: 'everyone' } as const
const OPENABLE = new Set(['running', 'sleeping', 'deploying', 'linked'])

export function kindOf(row: ArtifactRowData): typeof PAGE | typeof APP {
  return row.app ? APP : PAGE
}

export function appDetailsHref(app: DataAppRow): string {
  return `/apps/detail/${encodeURIComponent(app.slug)}`
}

type AppLike = Pick<DataAppRow, 'kind' | 'state'>

export function canOpenApp(app: AppLike): boolean {
  return OPENABLE.has(app.state)
}

export function isUnpublished(app: AppLike): boolean {
  return app.kind !== 'linked' && app.state === 'created'
}

export function appStatus(app: AppLike): { label: string; tone: StatusTone } | null {
  if (app.kind === 'linked') return null
  if (app.state === 'error' || app.state === 'failed') return { label: 'Failed', tone: 'failed' }
  if (app.state === 'stopped') return { label: 'Stopped', tone: 'stopped' }
  if (app.state === 'deploying') return { label: 'Publishing', tone: 'running' }
  return null
}

export function appToRow(app: DataAppRow): ArtifactRowData {
  return {
    id: `${APP_PREFIX}${app.slug}`,
    title: app.name || app.effective_description || app.slug,
    url: canOpenApp(app) ? app.url : null,
    owner_user_id: app.owner_user_id,
    owner_email: app.owner_email,
    owner_name: app.owner_name ?? null,
    head_summary: isUnpublished(app)
      ? NOT_PUBLISHED
      : app.name
        ? app.effective_description || null
        : null,
    created_at: app.created_at,
    updated_at: app.last_deploy_at ?? app.updated_at,
    opens_total: app.opens_total ?? null,
    opens_unique: app.opens_unique ?? null,
    cover_url: app.cover_url ?? null,
    access_label: app.visibility ? ACCESS[app.visibility] : null,
    capabilities: null,
    app,
  }
}

export function appInPlace(place: Place, app: DataAppRow, me: string | null): boolean {
  const mine = app.owner_user_id === me || app.my_role === 'collaborator'
  if (place === 'mine') return mine
  if (place === 'shared') return app.sent_to_me === true
  return place === 'all' || place === 'instance'
}

export function appMatches(app: DataAppRow, q: string | undefined): boolean {
  if (!q) return true
  const needle = q.toLowerCase()
  return [app.name, app.slug, app.effective_description, app.owner_email].some((part) =>
    (part ?? '').toLowerCase().includes(needle),
  )
}

function titleHasEvery(row: ArtifactRowData, terms: readonly string[]): boolean {
  const title = (row.title ?? '').toLowerCase()
  return terms.every((term) => title.includes(term))
}

export function mergeRows(
  pages: readonly ArtifactRowData[],
  apps: readonly ArtifactRowData[],
  sort: Sort,
  q?: string,
): ArtifactRowData[] {
  if (apps.length === 0) return [...pages]
  if (sort === 'relevance') {
    const all = [...pages, ...apps]
    const terms = (q ?? '').toLowerCase().split(/\s+/).filter(Boolean)
    if (terms.length === 0) return all
    return [
      ...all.filter((row) => titleHasEvery(row, terms)),
      ...all.filter((row) => !titleHasEvery(row, terms)),
    ]
  }
  const time = (row: ArtifactRowData) =>
    Date.parse((sort === 'created' ? row.created_at : row.updated_at) ?? '') || 0
  const by =
    sort === 'title'
      ? (a: ArtifactRowData, b: ArtifactRowData) => (a.title ?? '').localeCompare(b.title ?? '')
      : sort === 'opens'
        ? (a: ArtifactRowData, b: ArtifactRowData) => (b.opens_total ?? -1) - (a.opens_total ?? -1)
        : (a: ArtifactRowData, b: ArtifactRowData) => time(b) - time(a)
  return [...pages, ...apps].sort(by)
}
