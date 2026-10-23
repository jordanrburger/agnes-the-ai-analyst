import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import type { EditorMode } from './frontMatter'

export type WorkingCopy = components['schemas']['WorkingCopyOut']
export type WorkingCopyCreated = components['schemas']['WorkingCopyCreated']
export type WorkingCopySummary = components['schemas']['WorkingCopySummary']
export type Published = components['schemas']['WorkingCopyPublished']
export type CommentThread = components['schemas']['ArtifactCommentThread']

export const KEYS = {
  mine: ['artifact-editor', 'mine'] as const,
  copy: (id: string) => ['artifact-editor', 'copy', id] as const,
  comments: (artifactId: string) => ['artifact-editor', 'comments', artifactId] as const,
  base: (artifactId: string, version: number) =>
    ['artifact-editor', 'base', artifactId, version] as const,
}

export interface Draft {
  markdown: string
  title: string
  mode: EditorMode
}

export interface ErrorBody {
  error?: string
  message?: string
  hint?: string
  current_revision?: number
  head_version?: number
}

export function errorBody(error: unknown): ErrorBody {
  if (error instanceof ApiError && error.detail && typeof error.detail === 'object') {
    return error.detail as ErrorBody
  }
  return {}
}

export function errorCode(error: unknown): string {
  return errorBody(error).error ?? ''
}

export function isNetworkError(error: unknown): boolean {
  return !(error instanceof ApiError)
}

export function readableError(error: unknown, fallback: string): string {
  const body = errorBody(error)
  if (body.message) return body.hint ? `${body.message} (${body.hint})` : body.message
  if (error instanceof ApiError) return `${fallback} (HTTP ${error.status})`
  return fallback
}

const workingCopyPath = (id: string) => ({
  params: { path: { working_copy_id: id } } as never,
})

export function editorApi(api: ApiClient) {
  return {
    create: (body: { artifact_id?: string | null; title?: string | null; mode?: EditorMode }) =>
      unwrap(api.POST('/api/artifacts/working-copies', { body })),
    mine: (cursor?: string) =>
      unwrap(
        api.GET('/api/artifacts/working-copies', {
          params: { query: { limit: 50, ...(cursor ? { cursor } : {}) } },
        }),
      ),
    get: (id: string) =>
      unwrap(api.GET('/api/artifacts/working-copies/{working_copy_id}', workingCopyPath(id))),
    save: (id: string, draft: Draft, expectedRevision: number) =>
      unwrap(
        api.PUT('/api/artifacts/working-copies/{working_copy_id}', {
          ...workingCopyPath(id),
          body: {
            markdown: draft.markdown,
            title: draft.title,
            mode: draft.mode,
            expected_revision: expectedRevision,
          },
        }),
      ),
    remove: async (id: string): Promise<void> => {
      await unwrap(
        api.DELETE('/api/artifacts/working-copies/{working_copy_id}', workingCopyPath(id)),
      )
    },
    publish: (
      id: string,
      body: { revision: number; summary?: string | null; keywords?: string[] | null },
    ) =>
      unwrap(
        api.POST('/api/artifacts/working-copies/{working_copy_id}/publish', {
          ...workingCopyPath(id),
          body,
        }),
      ),
    previewCode: (id: string, revision: number) =>
      unwrap(
        api.POST('/api/artifacts/working-copies/{working_copy_id}/preview-code', {
          ...workingCopyPath(id),
          body: { revision },
        }),
      ),
    openComments: (artifactId: string) =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/comments', {
          params: { path: { artifact_id: artifactId }, query: { status: 'open' } } as never,
        }),
      ),
    baseVersion: (artifactId: string, version: number) =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/versions/{number}', {
          params: { path: { artifact_id: artifactId, number: version } } as never,
        }),
      ) as Promise<{ summary?: string | null; keywords?: string[] | null }>,
  }
}

export type EditorApi = ReturnType<typeof editorApi>
