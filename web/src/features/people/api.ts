import type { ApiClient } from '../../api/client'
import { ApiError, errorCode, fieldErrors, rawDetail, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { sessionFetch } from '../../api/sessionExpiry'
import type {
  AgentBrief,
  CorrectionIn,
  CorrectionOut,
  DirectoryPerson,
  JobDescriptionIn,
  JobDescriptionOut,
  LinesAnswer,
  PeopleGroupDetail,
  PeopleGroupList,
  PeopleSearchResponse,
  PeopleSearchRow,
  PeopleView,
  UnitTree,
} from './model'

export async function call<T>(
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE',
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

export const PEOPLE_KEY = ['people'] as const
export const PEOPLE_PAGE = 50

export interface PeopleQuery {
  q?: string
  view?: PeopleView
  views?: readonly PeopleView[]
  unit?: string
  includeAgents?: boolean
  limit?: number
  cursor?: string | null
}

export const peopleKey = (query: PeopleQuery) => [...PEOPLE_KEY, 'search', query] as const
export const unitsKey = [...PEOPLE_KEY, 'units'] as const
export const personKey = (email: string) => [...PEOPLE_KEY, 'person', email] as const
export const agentKey = (id: string) => [...PEOPLE_KEY, 'agent', id] as const
export const unitKey = (unit: string) => [...PEOPLE_KEY, 'unit', unit] as const
export interface GroupsQuery {
  q?: string
  limit?: number
  cursor?: string | null
}

export const GROUPS_PAGE = 50
export const GROUP_MEMBERS_PAGE = 100

export const groupsKey = (query: GroupsQuery) => [...PEOPLE_KEY, 'groups', query] as const
export const groupKey = (id: string, query: GroupsQuery) =>
  [...PEOPLE_KEY, 'group', id, query] as const

function groupsPath(base: string, query: GroupsQuery, fallback: number): string {
  const params = new URLSearchParams()
  if (query.q) params.set('q', query.q)
  params.set('limit', String(query.limit ?? fallback))
  if (query.cursor) params.set('cursor', query.cursor)
  return `${base}?${params.toString()}`
}

export const jobDescriptionKey = [...PEOPLE_KEY, 'job-description'] as const

function searchPath(query: PeopleQuery): string {
  const params = new URLSearchParams()
  if (query.q) params.set('q', query.q)
  if (query.view && query.view !== 'everyone') params.set('view', query.view)
  query.views?.forEach((view) => params.append('view', view))
  if (query.unit) params.set('unit', query.unit)
  if (query.includeAgents) params.set('include_agents', 'true')
  params.set('limit', String(query.limit ?? PEOPLE_PAGE))
  if (query.cursor) params.set('cursor', query.cursor)
  return `/api/directory/people?${params.toString()}`
}

export const peopleApi = {
  search: (query: PeopleQuery): Promise<PeopleSearchResponse> => call('GET', searchPath(query)),
  units: (): Promise<UnitTree> => call('GET', '/api/directory/units'),
  person: (email: string): Promise<DirectoryPerson> =>
    call('GET', `/api/directory/person?email=${encodeURIComponent(email)}`),
  unit: (name: string, responsibilities?: string): Promise<DirectoryUnit> =>
    call(
      'GET',
      `/api/directory/unit?name=${encodeURIComponent(name)}${
        responsibilities ? `&responsibilities=${encodeURIComponent(responsibilities)}` : ''
      }`,
    ),
  agent: (id: string): Promise<AgentBrief> =>
    call('GET', `/api/v1/agents/${encodeURIComponent(id)}`),
  groups: (query: GroupsQuery): Promise<PeopleGroupList> =>
    call('GET', groupsPath('/api/directory/groups', query, GROUPS_PAGE)),
  group: (id: string, query: GroupsQuery): Promise<PeopleGroupDetail> =>
    call(
      'GET',
      groupsPath(`/api/directory/groups/${encodeURIComponent(id)}`, query, GROUP_MEMBERS_PAGE),
    ),
  jobDescription: (): Promise<JobDescriptionOut> =>
    call('GET', '/api/directory/me/job-description'),
  saveJobDescription: (body: JobDescriptionIn): Promise<JobDescriptionOut> =>
    call('PUT', '/api/directory/me/job-description', body),
  reportCorrection: (body: CorrectionIn): Promise<CorrectionOut> =>
    call('POST', '/api/directory/corrections', body),
  confirmCorrection: (id: string): Promise<CorrectionOut> =>
    call('POST', `/api/directory/corrections/${encodeURIComponent(id)}/confirm`),
}

export interface LinesQuery {
  root?: string
  depth: number
  focus?: string
  includeAgents?: boolean
  rootsOffset?: number
  highlights?: readonly string[]
  accessGroups?: readonly string[]
  unit?: string
  reveal?: boolean
  revealOffset?: number
}

export const linesKey = (query: LinesQuery) => [...PEOPLE_KEY, 'reporting-lines', query] as const

function linesPath(query: LinesQuery): string {
  const params = new URLSearchParams()
  if (query.root) params.set('root', query.root)
  params.set('depth', String(query.depth))
  if (query.focus) params.set('focus', query.focus)
  if (query.includeAgents) params.set('include_agents', 'true')
  if (query.rootsOffset) params.set('roots_offset', String(query.rootsOffset))
  query.highlights?.forEach((lens) => params.append('highlight', lens))
  query.accessGroups?.forEach((id) => params.append('access_group', id))
  if (query.unit) params.set('unit', query.unit)
  if (query.reveal) params.set('reveal', 'true')
  if (query.revealOffset) params.set('reveal_offset', String(query.revealOffset))
  return `/api/directory/reporting-lines?${params.toString()}`
}

export function groupGone(error: unknown): boolean {
  if (!(error instanceof ApiError) || error.status !== 404) return false
  const detail = error.detail
  return (
    typeof detail === 'object' &&
    detail !== null &&
    'error' in detail &&
    (detail as { error: unknown }).error === 'people_group_not_found'
  )
}

export const reportingLines = (query: LinesQuery): Promise<LinesAnswer> =>
  call('GET', linesPath(query))

export const SEARCH_PAGE_MAX = 200
export const SEARCH_ALL_BOUND = 2000
export const SEARCH_EVERY_BOUND = 10000

export interface PeopleSearchAll {
  items: PeopleSearchRow[]
  total: number
  more: number
}

export async function searchAll(
  query: Omit<PeopleQuery, 'limit' | 'cursor'>,
  bound = SEARCH_ALL_BOUND,
): Promise<PeopleSearchAll> {
  const items: PeopleSearchRow[] = []
  let total = 0
  let cursor: string | null = null
  do {
    const page: PeopleSearchResponse = await peopleApi.search({
      ...query,
      limit: SEARCH_PAGE_MAX,
      cursor,
    })
    items.push(...page.data)
    total = Math.max(total, page.total)
    cursor = page.has_more ? page.next_cursor : null
  } while (cursor && items.length < bound)
  const kept = items.slice(0, bound)
  return { items: kept, total, more: Math.max(0, total - kept.length) }
}

export function directoryUnit(api: ApiClient, unit: string): Promise<DirectoryUnit> {
  return unwrap(api.GET('/api/directory/unit', { params: { query: { name: unit } } }))
}
