import type { ApiClient } from '../../api/client'
import { ApiError, errorCode, fieldErrors, rawDetail, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { sessionFetch } from '../../api/sessionExpiry'
import type {
  CorrectionIn,
  CorrectionOut,
  DirectoryPerson,
  JobDescriptionIn,
  JobDescriptionOut,
  LinesAnswer,
  PeopleSearchResponse,
  PeopleSearchRow,
  PeopleView,
  UnitTree,
} from './model'

export async function call<T>(
  method: 'GET' | 'POST' | 'PUT' | 'DELETE',
  path: string,
  body?: unknown,
): Promise<T> {
  const res = await sessionFetch(path, {
    method,
    credentials: 'include',
    headers: {
      Accept: 'application/json',
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) {
    const failure: unknown = await res.json().catch(() => null)
    const detail = rawDetail(failure)
    throw new ApiError(
      `${res.status}`,
      res.status,
      fieldErrors(failure),
      detail,
      failure,
      errorCode(detail) ?? errorCode(failure),
    )
  }
  return (await res.json()) as T
}

export type DirectoryUnit = components['schemas']['DirectoryUnit']
export type DirectoryUnitMember = components['schemas']['DirectoryPersonCard']

export const PEOPLE_KEY = ['people'] as const
export const PEOPLE_PAGE = 50

export interface PeopleQuery {
  q?: string
  view?: PeopleView
  unit?: string
  includeAgents?: boolean
  limit?: number
  offset?: number
}

export const peopleKey = (query: PeopleQuery) => [...PEOPLE_KEY, 'search', query] as const
export const unitsKey = [...PEOPLE_KEY, 'units'] as const
export const personKey = (email: string) => [...PEOPLE_KEY, 'person', email] as const
export const unitKey = (unit: string) => [...PEOPLE_KEY, 'unit', unit] as const
export const jobDescriptionKey = [...PEOPLE_KEY, 'job-description'] as const

function searchPath(query: PeopleQuery): string {
  const params = new URLSearchParams()
  if (query.q) params.set('q', query.q)
  if (query.view && query.view !== 'everyone') params.set('view', query.view)
  if (query.unit) params.set('unit', query.unit)
  if (query.includeAgents) params.set('include_agents', 'true')
  params.set('limit', String(query.limit ?? PEOPLE_PAGE))
  if (query.offset) params.set('offset', String(query.offset))
  return `/api/directory/people?${params.toString()}`
}

export const peopleApi = {
  search: (query: PeopleQuery): Promise<PeopleSearchResponse> => call('GET', searchPath(query)),
  units: (): Promise<UnitTree> => call('GET', '/api/directory/units'),
  person: (email: string): Promise<DirectoryPerson> =>
    call('GET', `/api/directory/person?email=${encodeURIComponent(email)}`),
  jobDescription: (): Promise<JobDescriptionOut> =>
    call('GET', '/api/directory/me/job-description'),
  saveJobDescription: (body: JobDescriptionIn): Promise<JobDescriptionOut> =>
    call('PUT', '/api/directory/me/job-description', body),
  reportCorrection: (body: CorrectionIn): Promise<CorrectionOut> =>
    call('POST', '/api/directory/corrections', body),
}

export interface LinesQuery {
  root?: string
  depth: number
  focus?: string
  includeAgents?: boolean
  rootsOffset?: number
}

export const linesKey = (query: LinesQuery) => [...PEOPLE_KEY, 'reporting-lines', query] as const

function linesPath(query: LinesQuery): string {
  const params = new URLSearchParams()
  if (query.root) params.set('root', query.root)
  params.set('depth', String(query.depth))
  if (query.focus) params.set('focus', query.focus)
  if (query.includeAgents) params.set('include_agents', 'true')
  if (query.rootsOffset) params.set('roots_offset', String(query.rootsOffset))
  return `/api/directory/reporting-lines?${params.toString()}`
}

export const reportingLines = (query: LinesQuery): Promise<LinesAnswer> =>
  call('GET', linesPath(query))

export const SEARCH_PAGE_MAX = 200
export const SEARCH_ALL_BOUND = 2000

export interface PeopleSearchAll {
  items: PeopleSearchRow[]
  total: number
  more: number
}

export async function searchAll(
  query: Omit<PeopleQuery, 'limit' | 'offset'>,
  bound = SEARCH_ALL_BOUND,
): Promise<PeopleSearchAll> {
  const first = await peopleApi.search({ ...query, limit: SEARCH_PAGE_MAX })
  const end = Math.min(first.total, bound)
  const offsets: number[] = []
  for (let offset = first.items.length; offset < end; offset += SEARCH_PAGE_MAX)
    offsets.push(offset)
  const rest = await Promise.all(
    offsets.map((offset) => peopleApi.search({ ...query, limit: SEARCH_PAGE_MAX, offset })),
  )
  const items = [first, ...rest].flatMap((page) => page.items).slice(0, bound)
  const total = Math.max(first.total, ...rest.map((page) => page.total))
  return { items, total, more: Math.max(0, total - items.length) }
}

export function directoryUnit(api: ApiClient, unit: string): Promise<DirectoryUnit> {
  return unwrap(api.GET('/api/directory/unit', { params: { query: { name: unit } } }))
}
