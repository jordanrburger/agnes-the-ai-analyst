import type {
  Collection,
  FacetQuery,
  ListQuery,
  PreviewSearch,
  SortKey,
  StatusFilter,
} from './types'

const COLLECTIONS: readonly Collection[] = [
  'all',
  'mine',
  'shared',
  'watching',
  'agents',
  'trash',
  'instance',
]
const STATUSES: readonly StatusFilter[] = ['all', 'final', 'draft']
export const SORTS: readonly SortKey[] = ['updated', 'created', 'title', 'opens']

function text(raw: unknown): string | undefined {
  return typeof raw === 'string' && raw.trim() !== '' ? raw : undefined
}

export function validateSearch(raw: Record<string, unknown>): PreviewSearch {
  const out: PreviewSearch = {}
  const view = COLLECTIONS.find((c) => c === raw.view)
  if (raw.status === 'trashed') out.view = 'trash'
  else if (view && view !== 'all') out.view = view
  const status = STATUSES.find((s) => s === raw.status)
  if (status && status !== 'all' && out.view !== 'trash') out.status = status
  for (const key of ['q', 'topic', 'owner', 'agent', 'label', 'sel'] as const) {
    const value = text(raw[key])
    if (value !== undefined) out[key] = value
  }
  const sort = SORTS.find((k) => k === raw.sort)
  if (sort && sort !== 'updated') out.sort = sort
  if (raw.live === true || raw.live === 'true') out.live = true
  return out
}

export function collectionOf(search: PreviewSearch): Collection {
  return search.view ?? 'all'
}

export function statusOf(search: PreviewSearch): StatusFilter {
  return search.status ?? 'all'
}

type Scope = Pick<ListQuery, 'view' | 'watching' | 'made_by_agents' | 'include_trashed' | 'status'>

export function collectionScope(collection: Collection): Scope {
  switch (collection) {
    case 'mine':
      return { view: 'mine', include_trashed: false }
    case 'shared':
      return { view: 'shared', include_trashed: false }
    case 'watching':
      return { view: 'all', watching: true, include_trashed: false }
    case 'agents':
      return { view: 'mine', made_by_agents: true, include_trashed: false }
    case 'instance':
      return { view: 'instance', include_trashed: false }
    case 'trash':
      return { view: 'all', include_trashed: true, status: 'trashed' }
    default:
      return { view: 'all', include_trashed: false }
  }
}

export function refinements(search: PreviewSearch): Partial<FacetQuery> {
  const out: Partial<FacetQuery> = {}
  if (search.q) out.q = search.q
  if (search.topic) out.keyword = search.topic
  if (search.owner) out.owner = search.owner
  if (search.agent) out.agent = search.agent
  if (search.label) out.tag = search.label
  if (search.live) out.has_live_data = true
  return out
}

export function filterQuery(search: PreviewSearch): FacetQuery {
  return { ...collectionScope(collectionOf(search)), ...refinements(search) }
}

export function listQuery(
  search: PreviewSearch,
  status: 'final' | 'draft' | 'trashed',
  limit: number,
  offset: number,
): ListQuery {
  return {
    ...filterQuery(search),
    status,
    limit,
    offset,
    sort: search.sort ?? (search.q ? 'relevance' : 'updated'),
  }
}

export function currentPageLink(search: PreviewSearch): string {
  const params = new URLSearchParams()
  if (search.q) params.set('q', search.q)
  const collection = collectionOf(search)
  if (collection === 'trash') params.set('status', 'trashed')
  else {
    if (collection === 'mine' || collection === 'shared' || collection === 'instance')
      params.set('view', collection)
    const status = statusOf(search)
    if (status === 'final' || status === 'draft') params.set('status', status)
  }
  const qs = params.toString()
  return qs ? `/artifacts?${qs}` : '/artifacts'
}
