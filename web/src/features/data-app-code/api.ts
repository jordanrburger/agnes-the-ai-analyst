import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { sessionFetch } from '../../api/sessionExpiry'
import { dataAppDetailApi } from '../data-app-detail/api'

export type CodeTree = components['schemas']['CodeTreeOut']
export type CodeEntry = components['schemas']['CodeEntryOut']
export type CodeFile = components['schemas']['CodeFileOut']
export type CodeChanges = components['schemas']['CodeChangesOut']
export type CodeFileChange = components['schemas']['CodeFileChangeOut']

export type CommitOp =
  | { op: 'put'; path: string; part: string }
  | { op: 'delete'; path: string }
  | { op: 'move'; from: string; to: string }
  | { op: 'restore'; path: string; from: string }

export interface CommitManifest {
  base: string
  message: string | null
  ops: CommitOp[]
}

export interface CommitResult {
  sha: string
  reload: 'hot' | 'restart'
}

export type Resolution = { take: 'mine' | 'live' } | { content: string }

export interface UpdateBody {
  base: string
  main: string
  resolutions: Record<string, Resolution>
}

export type UpdateResult = components['schemas']['CodeUpdateOut']
export type PublishResult = components['schemas']['PublishDraftOut']

export interface UpdateConflict {
  path: string
  kind: 'content' | 'binary' | 'delete_modify'
  base: string | null
  mine: string | null
  live: string | null
}

export interface UpdateConflicts {
  conflicts: UpdateConflict[]
  merged: string[]
}

export type CopyFromLiveResult = components['schemas']['CopyFromLiveOut']

export interface CopyFromLiveNames {
  variables: string[] | null
  secrets: string[] | null
}

export interface CreatedDraft {
  slug: string
  branch: string
}

const DRAFT_SUFFIXES = [undefined, 2, 3, 4, 5, 6, 7, 8, 9]

async function readBody(response: Response): Promise<unknown> {
  try {
    return await response.json()
  } catch {
    return null
  }
}

function failure(body: unknown, response: Response): ApiError {
  const detail =
    body && typeof body === 'object' && 'detail' in body
      ? (body as { detail: unknown }).detail
      : undefined
  return new ApiError(
    typeof detail === 'string' ? detail : `HTTP ${response.status}`,
    response.status,
    [],
    detail,
    body,
  )
}

export function staleBasePaths(error: unknown): string[] | null {
  if (!(error instanceof ApiError) || error.status !== 409 || error.detail !== 'stale_base')
    return null
  const paths = (error.body as { paths?: unknown } | undefined)?.paths
  return Array.isArray(paths) ? paths.filter((p): p is string => typeof p === 'string') : []
}

export function updateConflicts(error: unknown): UpdateConflicts | null {
  if (!(error instanceof ApiError) || error.status !== 409 || error.detail !== 'update_conflicts')
    return null
  const body = error.body as { conflicts?: unknown; merged?: unknown } | undefined
  if (!Array.isArray(body?.conflicts)) return null
  return {
    conflicts: body.conflicts as UpdateConflict[],
    merged: Array.isArray(body.merged)
      ? body.merged.filter((p): p is string => typeof p === 'string')
      : [],
  }
}

export function dataAppCodeApi(api: ApiClient) {
  return {
    tree: (slug: string, q: { ref?: string; base?: string }): Promise<CodeTree> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/code/tree', {
          params: { path: { slug }, query: { ref: q.ref, base: q.base } },
        }),
      ),
    file: (slug: string, path: string, ref?: string): Promise<CodeFile> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/code/file', {
          params: { path: { slug }, query: { path, ref } },
        }),
      ),
    changes: (slug: string, q: { base?: string; head?: string }): Promise<CodeChanges> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/code/changes', {
          params: { path: { slug }, query: { base: q.base, head: q.head } },
        }),
      ),
    commit: async (
      draftSlug: string,
      manifest: CommitManifest,
      parts: Record<string, Blob>,
    ): Promise<CommitResult> => {
      const form = new FormData()
      form.append('manifest', JSON.stringify(manifest))
      for (const [name, blob] of Object.entries(parts)) form.append(name, blob, name)
      const response = await sessionFetch(
        `/api/data-apps/${encodeURIComponent(draftSlug)}/code/commit`,
        { method: 'POST', credentials: 'include', body: form },
      )
      const body = await readBody(response)
      if (!response.ok) throw failure(body, response)
      return body as CommitResult
    },
    update: (draftSlug: string, body: UpdateBody): Promise<UpdateResult> =>
      unwrap(
        api.POST('/api/data-apps/{slug}/code/update', {
          params: { path: { slug: draftSlug } },
          body,
        }),
      ),
    publish: (
      parentSlug: string,
      draftSlug: string,
      expectedHead: string,
    ): Promise<PublishResult> =>
      unwrap(
        api.POST('/api/data-apps/{slug}/drafts/{draft_slug}/publish', {
          params: { path: { slug: parentSlug, draft_slug: draftSlug } },
          body: { expected_head: expectedHead },
        }),
      ),
    copyFromLive: (draftSlug: string, names: CopyFromLiveNames): Promise<CopyFromLiveResult> =>
      unwrap(
        api.POST('/api/data-apps/{slug}/secrets/copy-from-live', {
          params: { path: { slug: draftSlug } },
          body: names,
        }),
      ),
    createDraft: async (parentSlug: string, branch: string): Promise<CreatedDraft> => {
      for (const suffix of DRAFT_SUFFIXES) {
        const candidate = suffix ? `${branch}-${suffix}` : branch
        try {
          const created = (await unwrap(
            api.POST('/api/data-apps/{slug}/drafts', {
              params: { path: { slug: parentSlug } },
              body: { branch: candidate },
            }),
          )) as { slug: string; branch: string }
          await dataAppDetailApi(api)
            .deploy(created.slug, true)
            .catch(() => undefined)
          return { slug: created.slug, branch: created.branch }
        } catch (error) {
          if (error instanceof ApiError && error.status === 409 && error.message === 'slug_exists')
            continue
          throw error
        }
      }
      throw new ApiError('slug_exists', 409)
    },
  }
}
