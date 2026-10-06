import type { FacetSelection } from '../../patterns/facets'
import type { ArtifactRowData, ListQuery } from '../artifacts-preview/types'

export type Scope = 'all' | 'mine' | 'shared' | 'instance'
export type Status = 'final' | 'draft' | 'trashed'
export type Sort = 'updated' | 'created' | 'title' | 'opens' | 'relevance'
export type Place = 'all' | 'mine' | 'shared' | 'watching' | 'trash' | 'instance' | 'design-systems'

export const DESIGN_SYSTEMS_VIEW = 'design-systems'

export const FACET_KEYS = [
  'tags',
  'owner',
  'agent',
  'topic',
  'access',
  'edited',
  'comments',
] as const
export type FacetKey = (typeof FACET_KEYS)[number]

export type FiltersSearch = {
  view?: Exclude<Scope, 'all'> | typeof DESIGN_SYSTEMS_VIEW
  status?: Status
  q?: string
  watching?: boolean
  tagmatch?: 'any'
  live?: boolean
  sel?: string
  sort?: Sort
} & Partial<Record<FacetKey, string>>

export const PLACE_TITLES: Record<Place, string> = {
  all: 'All I can see',
  mine: 'My work',
  shared: 'Sent to me',
  watching: 'Watching',
  trash: 'Trash',
  instance: 'All on instance',
  'design-systems': 'Design systems',
}

export const PLACE_DESCRIPTIONS: Record<Place, string> = {
  all: 'Everything you can open: yours, and what others shared with you or with everyone.',
  mine: 'Artifacts you own, including the ones your agents made for you.',
  shared: 'Artifacts sent to you or to one of your groups.',
  watching: 'Artifacts you hear about when they get a new version or a comment.',
  trash: 'Artifacts moved to trash. Restoring one brings it back as a draft.',
  instance: 'Every artifact on this instance, private ones included. Only admins see this.',
  'design-systems':
    'A design system gives artifacts a consistent look: colours, type and components, with a style guide.',
}

export const STATUS_LABELS: Record<Exclude<Status, 'trashed'>, string> = {
  final: 'Final',
  draft: 'Drafts',
}

export const SORT_LABELS: Record<Sort, string> = {
  updated: 'Last edited',
  created: 'Created',
  title: 'Title',
  opens: 'Most opened',
  relevance: 'Best match',
}

export const ROW_LIMIT = 200
export const YOU = 'You'
export const LIVE_DATA = 'Live data'

const SCOPES: readonly Exclude<Scope, 'all'>[] = ['mine', 'shared', 'instance']
const STATUSES: readonly Status[] = ['final', 'draft', 'trashed']
const SORTS: readonly Sort[] = ['updated', 'created', 'title', 'opens', 'relevance']

function text(raw: unknown): string | undefined {
  const value = typeof raw === 'number' || typeof raw === 'boolean' ? String(raw) : raw
  return typeof value === 'string' && value.trim() !== '' ? value.trim() : undefined
}

function flag(raw: unknown): boolean {
  return raw === true || raw === 'true' || raw === '1' || raw === 1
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

function joinValues(values: readonly string[]): string | undefined {
  return values.length > 0
    ? values.map((v) => v.replace(/\\/g, '\\\\').replace(/,/g, '\\,')).join(',')
    : undefined
}

export function validateSearch(raw: Record<string, unknown>): FiltersSearch {
  if (raw.view === DESIGN_SYSTEMS_VIEW) {
    const q = text(raw.q)
    return q ? { view: DESIGN_SYSTEMS_VIEW, q } : { view: DESIGN_SYSTEMS_VIEW }
  }
  const out: FiltersSearch = {}
  const view = SCOPES.find((s) => s === raw.view)
  if (view) out.view = view
  const status = raw.view === 'trash' ? 'trashed' : STATUSES.find((s) => s === raw.status)
  if (status) out.status = status
  const q = text(raw.q)
  if (q) out.q = q
  for (const key of FACET_KEYS) {
    const values = splitValues(raw[key])
    const legacy = key === 'tags' ? text(raw.tag) : undefined
    if (legacy && !values.includes(legacy)) values.push(legacy)
    const joined = joinValues(values)
    if (joined) out[key] = joined
  }
  if (raw.tagmatch === 'any') out.tagmatch = 'any'
  if (flag(raw.live) || splitValues(raw.data).includes(LIVE_DATA)) out.live = true
  const sel = text(raw.sel)
  if (sel) out.sel = sel
  if (flag(raw.watching)) out.watching = true
  const sort = SORTS.find((s) => s === raw.sort)
  if (sort && (sort !== 'relevance' || out.q)) out.sort = sort
  if (out.status === 'trashed') delete out.view
  if (out.view || out.status === 'trashed') delete out.watching
  if (out.view === 'mine') delete out.owner
  return out
}

const LEGACY_KEYS = new Set(['made_by', 'data'])

export function nextSearch(next: FiltersSearch): FiltersSearch {
  return validateSearch(
    Object.fromEntries(Object.entries(next).filter(([key]) => !LEGACY_KEYS.has(key))),
  )
}

export function scopeOf(search: FiltersSearch): Scope {
  return search.view === DESIGN_SYSTEMS_VIEW ? 'all' : (search.view ?? 'all')
}

export function placeOf(search: FiltersSearch): Place {
  if (search.view === DESIGN_SYSTEMS_VIEW) return 'design-systems'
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
    case 'design-systems':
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

export function goToPlace(search: FiltersSearch, place: Place): FiltersSearch {
  if (place === 'design-systems' || placeOf(search) === 'design-systems') return placeSearch(place)
  const sel = { ...selectionOf(search) }
  if (place === 'shared' && sel.owner) sel.owner = sel.owner.filter((v) => v !== YOU)
  const keep = withSelection(
    {
      q: search.q,
      live: search.live,
      tagmatch: search.tagmatch,
      sort: search.sort,
      status: search.status === 'trashed' || place === 'trash' ? undefined : search.status,
    },
    sel,
  )
  return validateSearch({ ...keep, ...placeSearch(place) } as Record<string, unknown>)
}

export function goToTag(search: FiltersSearch, tag: string): FiltersSearch {
  return validateSearch({
    ...goToPlace(search, 'all'),
    tags: joinValues([tag]),
    tagmatch: undefined,
  } as Record<string, unknown>)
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
  return query
}

export function clearFilters(search: FiltersSearch): FiltersSearch {
  return {
    ...placeSearch(placeOf(search)),
    sel: search.sel,
    sort: search.sort === 'relevance' ? undefined : search.sort,
  }
}

export function isFiltered(search: FiltersSearch): boolean {
  return Boolean(
    search.q ||
    search.live ||
    FACET_KEYS.some((key) => search[key]) ||
    (search.status && search.status !== 'trashed'),
  )
}

export function isSentToMe(
  row: Pick<ArtifactRowData, 'access_label' | 'shared_directly'>,
): boolean {
  return row.access_label === 'selected' || row.shared_directly === true
}

export function currentPageLink(search: FiltersSearch): string {
  const params = new URLSearchParams()
  if (search.view) params.set('view', search.view)
  if (search.status) params.set('status', search.status)
  if (search.q) params.set('q', search.q)
  const tags = tagsOf(search)
  if (tags.length === 1) params.set('tag', tags[0]!)
  const topic = splitValues(search.topic)
  if (topic.length === 1) params.set('keyword', topic[0]!)
  if (search.watching) params.set('watching', '1')
  if (search.live) params.set('live', '1')
  const qs = params.toString()
  return qs ? `/artifacts?${qs}` : '/artifacts'
}

export function searchHref(search: FiltersSearch): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(search))
    if (value !== undefined && value !== false) params.set(key, String(value))
  const qs = params.toString()
  return qs ? `/artifacts-filters?${qs}` : '/artifacts-filters'
}

export function onlySelectionChanged(before: FiltersSearch, after: FiltersSearch): boolean {
  const rest = (s: FiltersSearch) => JSON.stringify(nextSearch({ ...s, sel: undefined }))
  return rest(before) === rest(after)
}
