import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { ApiError, errorCode, fieldErrors, rawDetail, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { sessionFetch } from '../../api/sessionExpiry'
import type { ImportBody } from './importFile'
import type { CorrectionList, CorrectionOut, OrphanList } from '../people/model'

export type DirectorySource = components['schemas']['DirectorySource']
export type DirectoryImportResult = components['schemas']['DirectoryImportResult']
export type DirectoryImportDryRun = components['schemas']['DirectoryImportDryRun']
export type DirectorySourceRemoved = components['schemas']['DirectorySourceRemoved']
export type AgentTransferred = components['schemas']['AdminAgentTransferred']

export const ADMIN_DIRECTORY_KEY = ['admin-directory'] as const
export const sourcesKey = [...ADMIN_DIRECTORY_KEY, 'sources'] as const
export const correctionsKey = [...ADMIN_DIRECTORY_KEY, 'corrections'] as const
export const orphansKey = [...ADMIN_DIRECTORY_KEY, 'orphans'] as const
export const CORRECTIONS_PAGE = 100
export const CORRECTIONS_SEARCH_BOUND = 2000

export function nextCorrectionsCursor(page: CorrectionList): string | undefined {
  return page.has_more ? (page.next_cursor ?? undefined) : undefined
}

async function call<T>(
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

const sourcePath = (source: string) => `/api/admin/directory/sources/${encodeURIComponent(source)}`

export function previewImport(source: string, body: ImportBody): Promise<DirectoryImportDryRun> {
  return call('PUT', sourcePath(source), { ...body, dry_run: true })
}

export function importSource(source: string, body: ImportBody): Promise<DirectoryImportResult> {
  return call('PUT', sourcePath(source), { ...body, dry_run: false })
}

export function removeSource(source: string): Promise<DirectorySourceRemoved> {
  return call('DELETE', sourcePath(source))
}

export function adminDirectoryApi(api: ApiClient) {
  return {
    sources: async (): Promise<DirectorySource[]> =>
      (await unwrap(api.GET('/api/admin/directory/sources'))).sources,
    corrections: (cursor?: string | null): Promise<CorrectionList> =>
      call(
        'GET',
        `/api/admin/directory/corrections?limit=${CORRECTIONS_PAGE}${
          cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''
        }`,
      ),
    decide: (id: string, decision: 'apply' | 'decline'): Promise<CorrectionOut> =>
      call('POST', `/api/admin/directory/corrections/${encodeURIComponent(id)}/decide`, {
        decision,
      }),
    orphans: (): Promise<OrphanList> => call('GET', '/api/admin/directory/orphans'),
    transfer: (agentId: string, newOwnerUserId: string): Promise<AgentTransferred> =>
      unwrap(
        api.POST('/api/admin/agents/{agent_id}/transfer-ownership', {
          params: { path: { agent_id: agentId } },
          body: { new_owner_user_id: newOwnerUserId },
        }),
      ),
  }
}

export type AdminDirectoryApi = ReturnType<typeof adminDirectoryApi>

function failureCode(error: unknown): string | undefined {
  if (!(error instanceof ApiError)) return undefined
  const detail = error.detail
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object') {
    const { code, error: named } = detail as { code?: unknown; error?: unknown }
    if (typeof code === 'string') return code
    if (typeof named === 'string') return named
  }
  return error.code
}

export function serverMessage(error: unknown): string | undefined {
  if (!(error instanceof ApiError)) return undefined
  const detail = error.detail
  if (!detail || typeof detail !== 'object') return undefined
  const { message } = detail as { message?: unknown }
  return typeof message === 'string' && message.trim() !== '' ? message.trim() : undefined
}

export function directoryFailure(error: unknown): string {
  const message = serverMessage(error)
  if (!message) return humanError(error)
  const sentence = message.charAt(0).toUpperCase() + message.slice(1)
  return /[.!?]$/.test(sentence) ? sentence : `${sentence}.`
}

const DECIDE_FAILURES: Record<string, string> = {
  directory_correction_decided: 'Another admin already decided this report. It leaves the list.',
  directory_correction_not_found: 'This report no longer exists. It leaves the list.',
}

const TRANSFER_FAILURES: Record<string, string> = {
  super_admin_required: 'Only a super admin can transfer an agent.',
  admin_elevation_paused: 'Admin rights are paused right now. Try again once they are back.',
  user_not_found: 'That person no longer has an account. Pick someone else.',
  user_inactive: 'That person was deactivated. Pick someone else.',
  already_owner: 'That person already owns this agent.',
  system_user_cannot_own: 'A platform account cannot own a person’s agent.',
  default_agent_untransferable: 'A built-in agent stays with its account.',
  system_agent_untransferable: 'This agent is part of the platform, not a person’s.',
  agent_changed: 'The agent changed while it was being transferred. Try again.',
}

export function decideFailure(error: unknown): string {
  const code = failureCode(error)
  return (code && DECIDE_FAILURES[code]) || directoryFailure(error)
}

export function decideSettled(error: unknown): boolean {
  const code = failureCode(error)
  return code === 'directory_correction_decided' || code === 'directory_correction_not_found'
}

export function transferFailure(error: unknown): string {
  const code = failureCode(error)
  return (code && TRANSFER_FAILURES[code]) || humanError(error)
}
