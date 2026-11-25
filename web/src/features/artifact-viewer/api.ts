import type { RequestOutcome } from '../artifact-detail/requestOutcome'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import type { components } from '../../api/schema'
import { readArtifact, readArtifactForViewer } from '../../artifactOpen'

import { decideArtifactAccess } from '../artifact-access/api'

export type ArtifactView = components['schemas']['ArtifactDetail']
export type ViewerContext = components['schemas']['ArtifactViewerContext']
export type VersionRow = components['schemas']['ArtifactVersionListed']

export interface VersionList {
  rows: VersionRow[]
  readerVersion: number | null
}

export interface ThreadRow {
  id: string
  status?: string
  created_at?: string | null
  last_activity_at?: string | null
  author_user_id?: string | null
}

export interface AccessRequest {
  id: string
  message?: string | null
  created_at?: string | null
  requester?: { name?: string | null; email?: string | null } | null
  data_outcome?: RequestOutcome
}

export const VIEWER_KEYS = {
  artifact: (id: string) => ['artifact-viewer', id, 'artifact'] as const,
  versions: (id: string) => ['artifact-viewer', id, 'versions'] as const,
  threads: (id: string) => ['artifact-viewer', id, 'threads'] as const,
  requests: (id: string) => ['artifact-viewer', id, 'requests'] as const,
}

async function unwrap<T>(call: Promise<{ data?: unknown; error?: unknown; response: Response }>) {
  const { data, error, response } = await call
  if (error || !response.ok) throw new ApiError(errorText(error, response), response.status)
  return data as T
}

function errorText(error: unknown, response: Response): string {
  const detail = (error as { detail?: unknown } | undefined)?.detail
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object' && 'message' in detail)
    return String((detail as { message: unknown }).message)
  return `Request failed (HTTP ${response.status})`
}

export function viewerApi(api: ApiClient, id: string) {
  const path = { params: { path: { artifact_id: id } } }
  return {
    artifact: () => unwrap<ArtifactView>(readArtifact(api, id)),
    firstArtifact: () => unwrap<ArtifactView>(readArtifactForViewer(api, id)),
    versions: async (): Promise<VersionList> => {
      const page = await unwrap<{ data: VersionRow[]; reader_version?: number | null }>(
        api.GET('/api/artifacts/{artifact_id}/versions', path as never),
      )
      return { rows: page.data, readerVersion: page.reader_version ?? null }
    },
    threads: async () =>
      (
        await unwrap<{ data?: ThreadRow[] }>(
          api.GET('/api/artifacts/{artifact_id}/comments', path as never),
        )
      ).data ?? [],
    requests: async () =>
      (
        await unwrap<{ items?: AccessRequest[]; data?: AccessRequest[] }>(
          api.GET('/api/artifacts/access-requests', {
            params: { query: { artifact_id: id } },
          } as never),
        ).then((page) => ({ list: page.items ?? page.data }))
      ).list ?? [],
    decide: (requestId: string, decision: 'approve' | 'decline') =>
      decideArtifactAccess(api, requestId, decision),
    rename: (title: string) =>
      unwrap(api.PATCH('/api/artifacts/{artifact_id}', { ...path, body: { title } } as never)),
    trash: () => unwrap(api.DELETE('/api/artifacts/{artifact_id}', path as never)),
    restore: () => unwrap(api.POST('/api/artifacts/{artifact_id}/restore', path as never)),
    purge: () => unwrap(api.DELETE('/api/artifacts/{artifact_id}/purge', path as never)),
    rotateLink: () => unwrap(api.POST('/api/artifacts/{artifact_id}/rotate-link', path as never)),
    setPassword: (password: string) =>
      unwrap(
        api.PUT('/api/artifacts/{artifact_id}/password', { ...path, body: { password } } as never),
      ),
    clearPassword: () => unwrap(api.DELETE('/api/artifacts/{artifact_id}/password', path as never)),
    openEditor: (pageId?: string | void) =>
      unwrap<{ id: string }>(
        api.POST('/api/artifacts/working-copies', {
          body: { artifact_id: id, ...(pageId ? { page_id: pageId } : {}) },
        } as never),
      ),
  }
}

export type ViewerApi = ReturnType<typeof viewerApi>
