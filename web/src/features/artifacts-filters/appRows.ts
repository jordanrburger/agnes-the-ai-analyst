import { foldText } from '../../patterns/quickFilter'
import type { StatusTone } from '../../patterns/statusWords'
import { plainDescription } from '../data-apps-index/columns'
import { HOSTED, LINKED } from '../data-apps-index/state'
import type { DataAppRow } from '../data-apps-index/types'
import { isIsolatedOrigin } from '../data-app-view/model'
import type { Place, Sort } from './state'
import type { ArtifactRowData } from './types'
import type { TagCount } from './TagsField'

export const PAGE = 'Artifact'
export const SPACE = 'Space'
export const APP = 'App'
export const KINDS = [PAGE, SPACE, APP] as const
export const LEGACY_KINDS: Record<string, string> = { Page: PAGE }
export const NOT_PUBLISHED = 'Not published yet'
export { HOSTED, LINKED }
export const HOSTING = [HOSTED, LINKED] as const
export const APP_STATES = ['Running', 'Sleeping', 'Publishing', 'Stopped', 'Failed', NOT_PUBLISHED]
export const KIND_HINTS = {
  [PAGE]: 'Artifact: something to read, comment on and present.',
  [SPACE]: 'Space: a set of artifacts with a path through them.',
  [APP]: 'App: a tool you use, like a planner, form or explorer.',
} as const

export const APP_PREFIX = 'app:'
const ACCESS = { private: 'only_owner', shared: 'selected', workspace: 'everyone' } as const

export function kindOf(row: ArtifactRowData): typeof PAGE | typeof SPACE | typeof APP {
  return row.app ? APP : row.is_space ? SPACE : PAGE
}

export function appDetailsHref(app: Pick<DataAppRow, 'slug'>): string {
  return `/apps/detail/${encodeURIComponent(app.slug)}`
}

export function needsStandaloneOpen(
  app: Pick<DataAppRow, 'reachable' | 'url' | 'my_role'> & { trashed_at?: string | null },
): boolean {
  return canOpenApp(app) && !isIsolatedOrigin(app.url) && app.my_role !== 'owner'
}

export function appSettingsInAgnesHref(
  app: Pick<DataAppRow, 'slug' | 'kind' | 'reachable' | 'url' | 'my_role'> & {
    is_draft?: boolean | null
    trashed_at?: string | null
  },
  inAgnes: boolean,
  hash?: string,
): string | null {
  const open = app.trashed_at ? null : appOpenHref(app, inAgnes)
  return open && (!hash || hash === 'labels') ? `${open}?settings=about` : null
}

export function appOpenHref(
  app: Pick<DataAppRow, 'slug' | 'kind' | 'reachable' | 'url' | 'my_role'> & {
    is_draft?: boolean | null
    trashed_at?: string | null
  },
  inAgnes: boolean,
): string | null {
  return inAgnes && app.kind !== 'linked' && !app.is_draft && !needsStandaloneOpen(app)
    ? `/apps/view/${encodeURIComponent(app.slug)}`
    : null
}

type AppLike = Pick<DataAppRow, 'kind' | 'state'> & { trashed_at?: string | null }

export function canOpenApp(
  app: Pick<DataAppRow, 'reachable' | 'url'> & { trashed_at?: string | null },
): boolean {
  return app.reachable === true && Boolean(app.url) && !app.trashed_at
}

export function isUnpublished(app: AppLike): boolean {
  return app.kind !== 'linked' && app.state === 'created'
}

export function hostingOf(app: Pick<DataAppRow, 'kind'>): typeof HOSTED | typeof LINKED {
  return app.kind === 'linked' ? LINKED : HOSTED
}

export function appStateWord(app: AppLike): string | null {
  if (app.kind === 'linked') return null
  if (isUnpublished(app)) return NOT_PUBLISHED
  if (app.state === 'running') return 'Running'
  if (app.state === 'sleeping') return 'Sleeping'
  return appStatus(app)?.label ?? null
}

export function visibleAsAdmin(
  app: Pick<DataAppRow, 'my_role' | 'sent_to_me' | 'visibility'> & { visible_as_admin?: boolean },
): boolean {
  if (typeof app.visible_as_admin === 'boolean') return app.visible_as_admin
  return app.my_role === 'admin' && !app.sent_to_me && app.visibility !== 'workspace'
}

export function appStatus(app: AppLike): { label: string; tone: StatusTone } | null {
  if (app.trashed_at) return { label: 'In trash', tone: 'stopped' }
  if (app.kind === 'linked') return null
  if (app.state === 'error' || app.state === 'failed') return { label: 'Failed', tone: 'failed' }
  if (app.state === 'stopped') return { label: 'Stopped', tone: 'stopped' }
  if (app.state === 'deploying') return { label: 'Publishing', tone: 'running' }
  return null
}

export function appToRow(app: DataAppRow): ArtifactRowData {
  return {
    id: `${APP_PREFIX}${app.slug}`,
    title: app.name || plainDescription(app.effective_description) || app.slug,
    content_kind: 'document',
    url: canOpenApp(app) ? app.url : null,
    owner_user_id: app.owner_user_id,
    owner_email: app.owner_email,
    owner_name: app.owner_name ?? null,
    head_summary: app.name ? plainDescription(app.effective_description) || null : null,
    created_at: app.created_at,
    updated_at: app.last_deploy_at ?? app.updated_at,
    opens_total: app.opens_total ?? null,
    opens_unique: app.opens_unique ?? null,
    cover_url: app.cover_url ?? null,
    cover_source: app.cover_source ?? null,
    ...(app.trashed_at ? { status: 'trashed' as const } : {}),
    access_label: app.visibility ? ACCESS[app.visibility] : null,
    my_tags: app.my_labels ?? null,
    capabilities: { share: app.can_edit, edit: false, public_links: false, ask_agnes: false },
    app,
  }
}

export function appInPlace(place: Place, app: DataAppRow, me: string | null): boolean {
  const mine = app.owner_user_id === me || app.my_role === 'collaborator'
  if (place === 'mine') return mine
  if (place === 'shared') return app.sent_to_me === true
  return place === 'all' || place === 'instance'
}

export function appSearchText(app: DataAppRow): string[] {
  return [
    app.name,
    app.slug,
    app.effective_description,
    app.owner_email,
    app.service_account?.name ?? '',
  ]
}

export function appMatches(app: DataAppRow, q: string | undefined): boolean {
  if (!q) return true
  const haystack = appSearchText(app)
    .map((part) => part ?? '')
    .join(' ')
  const folded = foldText(haystack)
  return foldText(q)
    .split(/\s+/)
    .filter(Boolean)
    .every((term) => folded.includes(term))
}

function titleHasEvery(row: ArtifactRowData, terms: readonly string[]): boolean {
  const title = foldText(row.title ?? '')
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
    const terms = foldText(q ?? '')
      .split(/\s+/)
      .filter(Boolean)
    if (terms.length === 0) return all
    return [
      ...all.filter((row) => titleHasEvery(row, terms)),
      ...all.filter((row) => !titleHasEvery(row, terms)),
    ]
  }
  const time = (row: ArtifactRowData) =>
    Date.parse(
      (sort === 'created'
        ? (row.effective_created_at ?? row.created_at)
        : (row.effective_updated_at ?? row.updated_at)) ?? '',
    ) || 0
  const by =
    sort === 'title'
      ? (a: ArtifactRowData, b: ArtifactRowData) => (a.title ?? '').localeCompare(b.title ?? '')
      : sort === 'opens'
        ? (a: ArtifactRowData, b: ArtifactRowData) => (b.opens_total ?? -1) - (a.opens_total ?? -1)
        : (a: ArtifactRowData, b: ArtifactRowData) => time(b) - time(a)
  return [...pages, ...apps].sort(by)
}

export function mergeTagCounts(
  pageTags: readonly TagCount[],
  apps: readonly Pick<DataAppRow, 'my_labels'>[],
): TagCount[] {
  const counts = new Map<string, number>(pageTags.map((t) => [t.tag, t.count]))
  for (const app of apps)
    for (const tag of app.my_labels ?? []) counts.set(tag, (counts.get(tag) ?? 0) + 1)
  return [...counts]
    .map(([tag, count]) => ({ tag, count }))
    .sort((a, b) => a.tag.localeCompare(b.tag))
}

export function appLabelsOn(apps: readonly Pick<DataAppRow, 'my_labels'>[]): boolean {
  return apps.some((app) => app.my_labels != null)
}
