import { ApiError, errorCode, fieldErrors, rawDetail } from '../../api/errors'
import type { components } from '../../api/schema'
import { sessionFetch } from '../../api/sessionExpiry'
import { ADMIN_DIRECTORY_KEY } from './api'

export type ScimSourceConfig = components['schemas']['DirectorySourceConfig']
export type ScimSourceCreate = components['schemas']['DirectorySourceCreate']
export type ScimToken = components['schemas']['ScimTokenOut']

export const SCIM = 'scim'

export const isScimKind = (kind: string | null | undefined): boolean => kind === SCIM

export const DEPARTURE_GRACE_SETTING = 'directory.sync.departure_grace_days'

export const scimSourceKey = (name: string) =>
  [...ADMIN_DIRECTORY_KEY, 'scim-source', name] as const

export const scimSourceHref = (name: string): string =>
  `/admin/directory?tab=sources&source=${encodeURIComponent(name)}`

const sourcePath = (name: string) => `/api/admin/directory/sources/${encodeURIComponent(name)}`

async function send<T>(
  method: 'GET' | 'POST' | 'PATCH',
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
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

export const scimApi = {
  get: (name: string): Promise<ScimSourceConfig> => send('GET', sourcePath(name)),
  create: (body: ScimSourceCreate): Promise<ScimSourceConfig> =>
    send('POST', '/api/admin/directory/sources', body),
  setRank: (name: string, rank: number): Promise<unknown> =>
    send('PATCH', sourcePath(name), { rank }),
  issueToken: (name: string, expiresInDays?: number): Promise<ScimToken> =>
    send(
      'POST',
      `${sourcePath(name)}/scim-token`,
      expiresInDays === undefined ? undefined : { expires_in_days: expiresInDays },
    ),
}
