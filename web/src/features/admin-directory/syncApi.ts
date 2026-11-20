import { useQuery } from '@tanstack/react-query'
import { ApiError, errorCode, fieldErrors, rawDetail } from '../../api/errors'
import { sessionFetch } from '../../api/sessionExpiry'
import { ADMIN_DIRECTORY_KEY } from './api'
import type {
  DirectorySyncRunIn,
  DirectorySyncRunResult,
  DirectorySyncState,
  DirectorySyncStatus,
} from './syncModel'

export const DIRECTORY_SYNC_KEY = [...ADMIN_DIRECTORY_KEY, 'sync'] as const

const SYNC_PATH = '/api/admin/directory/sync'

async function call<T>(method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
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

function isCode(error: unknown, code: string): boolean {
  return error instanceof ApiError && error.status === 409 && error.code === code
}

function notAvailable(error: unknown): boolean {
  return (error instanceof ApiError && error.status === 501) || isCode(error, 'people_disabled')
}

export async function directorySyncStatus(): Promise<DirectorySyncState | null> {
  try {
    return { status: await call<DirectorySyncStatus>('GET', SYNC_PATH), off: false }
  } catch (error) {
    if (isCode(error, 'directory_sync_off')) return { status: null, off: true }
    if (notAvailable(error)) return null
    throw error
  }
}

export function runDirectorySync(body: DirectorySyncRunIn): Promise<DirectorySyncRunResult> {
  return call('POST', `${SYNC_PATH}/run`, body)
}

export function useDirectorySync(enabled: boolean) {
  return useQuery({
    queryKey: DIRECTORY_SYNC_KEY,
    queryFn: directorySyncStatus,
    retry: false,
    enabled,
  })
}
