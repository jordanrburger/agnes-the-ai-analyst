import type { FacetSelection } from '../../patterns/facets'
import { ORDER_LABELS } from '../../patterns/indexDisplay'
import { APP, LEGACY_KINDS, PAGE, SPACE } from './appRows'
import type { ArtifactRowData, FacetQuery, ListQuery } from './types'
import { searchFlag } from '../../searchParams'

export type Scope = 'all' | 'mine' | 'shared' | 'instance'
export type Sort = 'updated' | 'created' | 'title' | 'opens' | 'relevance'
export type Place =
  | 'all'
  | 'mine'
  | 'shared'
  | 'watching'
  | 'recent'
  | 'trash'
  | 'instance'
  | 'systems'

export const SYSTEMS_VIEW = 'systems'
const LEGACY_SYSTEMS_VIEWS = ['design-systems', 'content-systems'] as const
type LibraryView = typeof SYSTEMS_VIEW
export const RECENT_VIEW = 'recent'
type RecentView = typeof RECENT_VIEW

export function isRecentView(view: unknown): view is RecentView {
  return view === RECENT_VIEW
}

export function isLibraryView(view: unknown): view is LibraryView {
  return view === SYSTEMS_VIEW
}

function isSystemsView(view: unknown): boolean {
  return view === SYSTEMS_VIEW || LEGACY_SYSTEMS_VIEWS.some((v) => v === view)
}

function legacySel(view: unknown, sel: string | undefined): string | undefined {
  if (!sel || /^(design|content):/.test(sel)) return sel
  if (view === 'design-systems') return `design:${sel}`
  if (view === 'content-systems') return `content:${sel}`
  return sel
}

export const FACET_KEYS = [
  'kind',
  'hosting',
  'tags',
  'state',
  'data',
  'owner',
  'agent',
  'origin',
  'topic',
  'access',
  'edited',
  'comments',
  'space',
] as const
export type FacetKey = (typeof FACET_KEYS)[number]

export type FiltersSearch = {
  view?: Exclude<Scope, 'all'> | LibraryView | RecentView
  status?: 'trashed'
  q?: string
  watching?: boolean
  tagmatch?: 'any'
  topicmatch?: 'all'
  v?: string
  sel?: string
  sort?: Sort
} & Partial<Record<FacetKey, string>>

export const PLACE_TITLES: Record<Place, string> = {
  all: 'All',
  mine: 'Mine',
  shared: 'Shared with me',
  watching: 'Watching',
  recent: 'Recent',
  trash: 'Trash',
  instance: 'All on instance',
  systems: 'Systems',
}

export const PLACE_DESCRIPTIONS: Record<Place, string> = {
  all: 'Everything you can open: yours, and what others shared with you or with everyone.',
  mine: 'Artifacts you own, including the ones your agents made for you.',
  shared: 'Artifacts sent to you or to one of your groups.',
  watching: 'Artifacts you hear about when they get a new version or a comment.',
  recent: 'Artifacts you opened in the browser, newest first. Only you see this list.',
  trash: 'Artifacts moved to trash. Restoring one brings it back as a draft.',
  instance:
    'Every artifact on this instance, private ones included. Only admins see this, and only super admins while super admin mode is on.',
  systems:
    'How artifacts look and read: design systems give colours, type and components; document types give the outline; writing styles shape the sentences.',
}

export const SYSTEMS_SHORT_DESCRIPTION =
  'How artifacts look and read: design systems, document types and writing styles.'

export const SORT_LABELS: Record<Sort, string> = {
  updated: ORDER_LABELS.edited,
  created: ORDER_LABELS.created,
  title: ORDER_LABELS.name,
  opens: 'Most opened',
  relevance: 'Best match',
}

export const ORIGIN_LABELS: Readonly<Record<string, string>> = {
  person: 'People',
  agent: 'Agents',
  confluence: 'Confluence',
  notion: 'Notion',
}

export function originLabel(origin: string): string {
  return ORIGIN_LABELS[origin] ?? origin.charAt(0).toUpperCase() + origin.slice(1)
}

export const ROW_LIMIT = 200
export const YOU = 'You'
export const LIVE_DATA = 'Live data'
export const STATIC_DATA = 'Static'
export const REPORT = 'Report'

function canonicalKind(value: string): string {
  const legacy = Object.keys(LEGACY_KINDS).find((key) => key.toLowerCase() === value.toLowerCase())
  const named = legacy ? (LEGACY_KINDS[legacy] ?? value) : value
  return (
    [PAGE, SPACE, APP, REPORT].find((kind) => kind.toLowerCase() === named.toLowerCase()) ?? named
  )
}
export const DRAFT = 'Draft'
export const FINAL = 'Final'

const SCOPES: readonly Exclude<Scope, 'all'>[] = ['mine', 'shared', 'instance']
const SORTS: readonly Sort[] = ['updated', 'created', 'title', 'opens', 'relevance']

function text(raw: unknown): string | undefined {
  const value = typeof raw === 'number' || typeof raw === 'boolean' ? String(raw) : raw
  return typeof value === 'string' && value.trim() !== '' ? value.trim() : undefined
}

function topicOf(raw: unknown): string | undefined {
  return text(raw)?.toLowerCase().split(/\s+/).join(' ')
}

function splitEscaped(joined: string): string[] {
  const parts: string[] = []
  let current = ''
  for (let i = 0; i < joined.length; i += 1) {
    const ch = joined[i]
    if (ch === '\\' && i + 1 < joined.length) {
      i += 1
      current += joined[i]
    } else if (ch === ',') {
      parts.push(current)
      current = ''
    } else current += ch
  }
  parts.push(current)
  return parts
}

export function splitValues(raw: unknown): string[] {
  const parts = Array.isArray(raw) ? raw.map(text) : splitEscaped(text(raw) ?? '')
  const out: string[] = []
  for (const part of parts) {
    const value = part?.trim()
    if (value && !out.includes(value)) out.push(value)
  }
  return out
}

export function joinValues(values: readonly string[]): string | undefined {
  return values.length > 0
    ? values.map((v) => v.replace(/\\/g, '\\\\').replace(/,/g, '\\,')).join(',')
    : undefined
}

export function ownerIdsToNames(
  owner: string | undefined,
  rows: readonly ArtifactRowData[],
  nameOf: (row: ArtifactRowData) => string,
): string | undefined {
  const values = splitValues(owner)
  let changed = false
  const named = values.map((value) => {
    const row = rows.find((r) => r.owner_user_id === value)
    if (!row) return value
    changed = true
    return nameOf(row)
  })
  return changed ? joinValues([...new Set(named)]) : undefined
}

export function validateSearch(raw: Record<string, unknown>): FiltersSearch {
  if (isSystemsView(raw.view)) {
    const q = text(raw.q)
    const sel = legacySel(raw.view, text(raw.sel))
    return { view: SYSTEMS_VIEW, ...(q ? { q } : {}), ...(sel ? { sel } : {}) }
  }
  if (isRecentView(raw.view)) {
    const q = text(raw.q)
    return { view: RECENT_VIEW, ...(q ? { q } : {}) }
  }
  const out: FiltersSearch = {}
  const view = SCOPES.find((s) => s === raw.view)
  if (view) out.view = view
  if (raw.view === 'trash' || raw.status === 'trashed') out.status = 'trashed'
  const q = text(raw.q)
  if (q) out.q = q
  for (const key of FACET_KEYS) {
    const values = splitValues(raw[key])
    const legacy =
      key === 'tags'
        ? text(raw.tag)
        : key === 'state'
          ? raw.status === 'draft'
            ? DRAFT
            : raw.status === 'final'
              ? FINAL
              : undefined
          : key === 'data' && searchFlag(raw.live)
            ? LIVE_DATA
            : key === 'topic'
              ? topicOf(raw.keyword)
              : undefined
    if (legacy && !values.includes(legacy)) values.push(legacy)
    if (key === 'kind') values.splice(0, values.length, ...new Set(values.map(canonicalKind)))
    if (key === 'access')
      values.splice(
        0,
        values.length,
        ...new Set(values.map((v) => (v === 'Selected' ? 'People and groups' : v))),
      )
    const joined = joinValues(values)
    if (joined) out[key] = joined
  }
  if (out.edited) {
    const ranges = ['Today', 'Last 7 days', 'Last 30 days', 'Older than 30 days']
    const picked = splitValues(out.edited).map((v) => (v === 'Older' ? 'Older than 30 days' : v))
    const widest = ranges.filter((r) => picked.includes(r)).pop()
    if (widest) out.edited = widest
    else delete out.edited
  }
  if (raw.tagmatch === 'any') out.tagmatch = 'any'
  if (raw.topicmatch === 'all') out.topicmatch = 'all'
  const v = text(raw.v)
  if (v) out.v = v
  const sel = text(raw.sel)
  if (sel) out.sel = sel
  if (searchFlag(raw.watching)) out.watching = true
  const sort = SORTS.find((s) => s === raw.sort)
  if (sort && (sort !== 'relevance' || out.q)) out.sort = sort
  if (out.status === 'trashed') {
    delete out.view
    delete out.state
  }
  if (out.view || out.status === 'trashed') delete out.watching
  if (out.view === 'mine') delete out.owner
  return out
}

export function withoutStatusFilter(search: FiltersSearch): FiltersSearch {
  if (!search.state) return search
  const kept = joinValues(splitValues(search.state).filter((v) => v !== DRAFT && v !== FINAL))
  const out = { ...search }
  if (kept) out.state = kept
  else delete out.state
  return out
}

const LEGACY_KEYS = new Set(['made_by', 'live', 'tag', 'keyword'])

export function nextSearch(next: FiltersSearch): FiltersSearch {
  return validateSearch(
    Object.fromEntries(Object.entries(next).filter(([key]) => !LEGACY_KEYS.has(key))),
  )
}

export function scopeOf(search: FiltersSearch): Scope {
  return isLibraryView(search.view) || isRecentView(search.view) ? 'all' : (search.view ?? 'all')
}

export function placeOf(search: FiltersSearch): Place {
  if (isLibraryView(search.view)) return search.view
  if (isRecentView(search.view)) return 'recent'
  const scope = scopeOf(search)
  if (search.status === 'trashed') return 'trash'
  if (scope !== 'all') return scope
  if (search.watching) return 'watching'
  return 'all'
}

export function placeSearch(place: Place): FiltersSearch {
  switch (place) {
    case 'mine':
    case 'shared':
    case 'instance':
    case 'systems':
    case 'recent':
      return { view: place }
    case 'watching':
      return { watching: true }
    case 'trash':
      return { status: 'trashed' }
    default:
      return {}
  }
}

export function selectionOf(search: FiltersSearch): FacetSelection {
  const sel: Record<string, string[]> = {}
  for (const key of FACET_KEYS) {
    const values = splitValues(search[key])
    if (values.length > 0) sel[key] = values
  }
  return sel
}

export function withSelection(search: FiltersSearch, sel: FacetSelection): FiltersSearch {
  const next: FiltersSearch = { ...search }
  for (const key of FACET_KEYS) next[key] = joinValues(sel[key] ?? [])
  return next
}

export function tagsOf(search: FiltersSearch): string[] {
  return splitValues(search.tags)
}

export function defaultSort(search: FiltersSearch): Sort {
  return search.q ? 'relevance' : 'updated'
}

export function sortOf(search: FiltersSearch): Sort {
  return search.sort ?? defaultSort(search)
}

export function listQuery(search: FiltersSearch): ListQuery {
  const trash = search.status === 'trashed'
  const query: ListQuery = {
    view: scopeOf(search),
    include_trashed: trash,
    limit: ROW_LIMIT,
    offset: 0,
    sort: sortOf(search),
  }
  if (trash) query.status = 'trashed'
  if (search.q) query.q = search.q
  if (search.watching) query.watching = true
  const tags = tagsOf(search)
  if (tags.length > 0 && search.tagmatch !== 'any') query.tag = tags[0]
  const kinds = splitValues(search.kind)
  if (kinds.length > 0 && kinds.every((kind) => kind === REPORT)) query.report = true
  if (kinds.length > 0 && kinds.every((kind) => kind === SPACE)) query.is_space = true
  const topics = splitValues(search.topic)
  if (topics.length === 1 || (topics.length > 1 && search.topicmatch === 'all'))
    query.keyword = topics[0]
  const origins = splitValues(search.origin)
  if (origins.length === 1 && origins[0]) query.origin = origins[0]
  const spaces = splitValues(search.space)
  if (spaces.length === 1 && spaces[0]) query.space = spaces[0]
  return query
}

export const ARTIFACT_LIST_PAGE_SIZE = 50
export const ARTIFACT_DISPLAY_STORAGE_KEY = 'agnes.artifacts-filters.display'

export function pagedListQuery(search: FiltersSearch, spacesFirst: boolean): ListQuery {
  const query = listQuery(search)
  if (isFiltered(search)) return query
  return {
    ...query,
    limit: ARTIFACT_LIST_PAGE_SIZE,
    sort: spacesFirst ? 'spaces_first' : query.sort,
  }
}

export function originFacetQuery(query: ListQuery): FacetQuery {
  const facetQuery: FacetQuery = { ...query }
  delete facetQuery.origin
  delete (facetQuery as Partial<ListQuery>).limit
  delete (facetQuery as Partial<ListQuery>).offset
  delete (facetQuery as Partial<ListQuery>).sort
  return facetQuery
}

export function spaceFacetQuery(query: ListQuery): FacetQuery {
  const facetQuery = originFacetQuery(query)
  if (query.origin) facetQuery.origin = query.origin
  return facetQuery
}

export function clearFilters(search: FiltersSearch): FiltersSearch {
  return {
    ...placeSearch(placeOf(search)),
    v: search.v,
    sel: search.sel,
    sort: search.sort === 'relevance' ? undefined : search.sort,
  }
}

export function isFiltered(search: FiltersSearch): boolean {
  return Boolean(search.q || FACET_KEYS.some((key) => search[key]))
}

export function isSentToMe(
  row: Pick<ArtifactRowData, 'shared_directly' | 'via_group_ids'>,
): boolean {
  return row.shared_directly === true || (row.via_group_ids ?? []).some((id) => id !== 'everyone')
}

export function searchHref(search: FiltersSearch): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(search))
    if (value !== undefined && value !== false) params.set(key, String(value))
  const qs = params.toString()
  return qs ? `/artifacts?${qs}` : '/artifacts'
}
