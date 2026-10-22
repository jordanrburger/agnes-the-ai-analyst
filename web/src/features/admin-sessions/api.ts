import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'

export type SessionRow = components['schemas']['SessionRow']
export type SessionList = components['schemas']['SessionListResponse']
export type SessionSearch = components['schemas']['SessionSearchResponse']
export type SessionKpis = components['schemas']['SessionKpisResponse']
export type SessionFacets = components['schemas']['SessionFacetsResponse']
export type SessionSavedView = components['schemas']['SessionSavedView']
export type SessionAnnotation = components['schemas']['SessionAnnotation']

export const PAGE_SIZE = 50
export const DEFAULT_WINDOW = 10080
export const DEFAULT_SORT = 'started_at:desc'

export interface SessionsFilters {
  window: number
  anchor: 'uploaded' | 'started'
  username: string
  model: string
  source: string
  outcome: string
  review: string
  tag: string
  rating: string
  only_errors: boolean
  q: string
  sort: string
}

export const DEFAULT_FILTERS: SessionsFilters = {
  window: DEFAULT_WINDOW,
  anchor: 'uploaded',
  username: '',
  model: '',
  source: '',
  outcome: '',
  review: '',
  tag: '',
  rating: '',
  only_errors: false,
  q: '',
  sort: DEFAULT_SORT,
}

export const VIEW_KEYS = Object.keys(DEFAULT_FILTERS) as (keyof SessionsFilters)[]

export type SessionsResult =
  | { kind: 'list'; data: SessionList }
  | { kind: 'search'; data: SessionSearch }

function filterQuery(f: SessionsFilters) {
  const query: Record<string, string | number | boolean> = {
    since_minutes: f.window,
    anchor: f.anchor,
  }
  for (const key of ['username', 'model', 'source', 'outcome', 'review', 'tag', 'rating'] as const)
    if (f[key]) query[key] = f[key]
  if (f.only_errors) query.only_errors = true
  return query
}

export function isSearching(f: SessionsFilters): boolean {
  return f.q.trim().length >= 2
}

export const MAX_OFFSET = 50000

function annotationPath(row: SessionRow) {
  return {
    username: row.session_dir || '_',
    session_file: (row.session_file ?? '').split('/').pop() ?? '',
  }
}

export function sessionHref(row: SessionRow): string {
  const { username, session_file } = annotationPath(row)
  return `/admin/sessions/${encodeURIComponent(username)}/${encodeURIComponent(session_file)}`
}

export function currentView(f: SessionsFilters): Record<string, string | number | boolean> {
  const out: Record<string, string | number | boolean> = {}
  for (const key of VIEW_KEYS) {
    const value = f[key]
    if (value === '' || value === false) continue
    out[key] = value
  }
  return out
}

export function sessionsApi(api: ApiClient) {
  return {
    rows: async (f: SessionsFilters, page: number): Promise<SessionsResult> => {
      if (isSearching(f)) {
        const data = await unwrap(
          api.GET('/api/admin/sessions/search', {
            params: { query: { ...filterQuery(f), q: f.q.trim(), sort: f.sort, limit: PAGE_SIZE } },
          }),
        )
        return { kind: 'search', data }
      }
      const data = await unwrap(
        api.GET('/api/admin/sessions/list', {
          params: {
            query: {
              ...filterQuery(f),
              ...(f.q.trim() ? { q: f.q.trim() } : {}),
              sort: f.sort,
              limit: PAGE_SIZE,
              offset: (page - 1) * PAGE_SIZE,
            },
          },
        }),
      )
      return { kind: 'list', data }
    },
    kpis: (f: SessionsFilters): Promise<SessionKpis> =>
      unwrap(api.GET('/api/admin/sessions/kpis', { params: { query: filterQuery(f) } })),
    facets: (f: SessionsFilters): Promise<SessionFacets> =>
      unwrap(
        api.GET('/api/admin/sessions/facets', {
          params: { query: { since_minutes: f.window, anchor: f.anchor } },
        }),
      ),
    views: async (): Promise<SessionSavedView[] | null> => {
      const { data, response } = await api.GET('/api/admin/sessions/views')
      if (response.status === 501) return null
      if (!data) throw new Error('Could not load saved views.')
      return data.views
    },
    saveView: (name: string, f: SessionsFilters): Promise<SessionSavedView> =>
      unwrap(api.POST('/api/admin/sessions/views', { body: { name, query: currentView(f) } })),
    deleteView: (id: string): Promise<unknown> =>
      unwrap(
        api.DELETE('/api/admin/sessions/views/{view_id}', { params: { path: { view_id: id } } }),
      ),
    saveAnnotation: (row: SessionRow, body: Record<string, unknown>): Promise<SessionAnnotation> =>
      unwrap(
        api.PUT('/api/admin/sessions/{username}/{session_file}/annotation', {
          params: { path: annotationPath(row) },
          body,
        }),
      ),
    removeAnnotation: (row: SessionRow, expected: string | null): Promise<unknown> =>
      unwrap(
        api.DELETE('/api/admin/sessions/{username}/{session_file}/annotation', {
          params: {
            path: annotationPath(row),
            query: expected ? { expected_updated_at: expected } : {},
          },
        }),
      ),
  }
}

export type SessionsApi = ReturnType<typeof sessionsApi>
