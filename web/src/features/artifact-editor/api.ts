import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { currentBrand } from '../../brand'
import type { EditorMode } from './frontMatter'

export type WorkingCopy = components['schemas']['WorkingCopyOut']
export type WorkingCopyCreated = components['schemas']['WorkingCopyCreated']
export type WorkingCopySummary = components['schemas']['WorkingCopySummary']
export type Published = components['schemas']['WorkingCopyPublished']
export type WorkingCopySaved = components['schemas']['WorkingCopySaved']
export type ArtifactVersionRow = components['schemas']['ArtifactVersion']
export type CommentThread = components['schemas']['ArtifactCommentThread']
export type AssistRequest = components['schemas']['AssistRequest']
export type AssistTurn = components['schemas']['AssistTurnOut']
export type SlidesRequest = components['schemas']['SlidesRequest']
export type SlidesTurn = components['schemas']['SlidesTurnOut']
export type SummaryRequest = components['schemas']['SummaryRequest']
export type SummaryTurn = components['schemas']['SummaryTurnOut']
export type DiagramRequest = components['schemas']['DiagramRequest']
export type DiagramTurn = components['schemas']['DiagramTurnOut']
export type MessageRequest = components['schemas']['MessageRequest']
export type MessageTurn = components['schemas']['MessageTurnOut']
export type AssistOutcome = components['schemas']['AssistOutcomeRequest']['outcome']
export type AssistChat = components['schemas']['ChatOut']
export type AssistChatTurn = components['schemas']['ChatTurn']
export type PageItem = components['schemas']['PageItem']
export type PageVersionRow = components['schemas']['PageVersion']
export type PageChunk = components['schemas']['PageContent']
export type SpaceItem = components['schemas']['SpaceItem']
export type DraftPage = components['schemas']['DraftPage']
export type PagePublishOutcome = components['schemas']['PagePublishOutcome']

export const KEYS = {
  mine: ['artifact-editor', 'mine'] as const,
  copy: (id: string) => ['artifact-editor', 'copy', id] as const,
  comments: (artifactId: string) => ['artifact-editor', 'comments', artifactId] as const,
  base: (artifactId: string, pageId: string | null, version: number) =>
    ['artifact-editor', 'base', artifactId, pageId ?? 'home', version] as const,
  newest: (artifactId: string, pageId: string | null, round: number) =>
    ['artifact-editor', 'newest', artifactId, pageId ?? 'home', round] as const,
  behind: (artifactId: string, pageId: string | null) =>
    ['artifact-editor', 'behind', artifactId, pageId ?? 'home'] as const,
  pages: (artifactId: string) => ['artifact-editor', 'pages', artifactId] as const,
  drafts: (artifactId: string) => ['artifact-editor', 'page-drafts', artifactId] as const,
  changed: (artifactId: string) => ['artifact-editor', 'mine', 'page-changes', artifactId] as const,
  members: (artifactId: string) => ['artifact-editor', 'members', artifactId] as const,
  memberships: (artifactId: string) => ['artifact-editor', 'memberships', artifactId] as const,
  homeMode: (artifactId: string) => ['artifact-editor', 'home-mode', artifactId] as const,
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
  base_deleted?: boolean
  artifact_id?: string
  page_id?: string
  retry_after?: number
  root_working_copy_id?: string
  pages?: { working_copy_id: string; title?: string; code?: string; message?: string }[]
}

export function errorBody(error: unknown): ErrorBody {
  if (error instanceof ApiError && error.detail && typeof error.detail === 'object') {
    return error.detail as ErrorBody
  }
  if (error instanceof ApiError && error.body && typeof error.body === 'object') {
    return error.body as ErrorBody
  }
  return {}
}

const UPGRADE_STATUSES: ReadonlySet<number> = new Set([502, 503, 504])
const DEFAULT_RETRY_SECONDS = 15
const MAX_RETRY_SECONDS = 60

export function isTransient(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false
  return UPGRADE_STATUSES.has(error.status) || errorBody(error).error === 'server_upgrading'
}

export function retryAfterSeconds(error: unknown): number {
  const given = errorBody(error).retry_after
  if (typeof given !== 'number' || !Number.isFinite(given) || given <= 0)
    return DEFAULT_RETRY_SECONDS
  return Math.min(Math.ceil(given), MAX_RETRY_SECONDS)
}

export function isUpgrading(error: unknown): boolean {
  return error instanceof ApiError && errorBody(error).error === 'server_upgrading'
}

export const updatingStatus = (brand: string) => `${brand} is updating — your changes will be saved`
export const updatingRetry = (brand: string) => `${brand} is updating, try again in a minute.`
export const unreachableStatus = (brand: string) =>
  `${brand} is not reachable right now — your changes will be saved when it is back`
export const unreachableRetry = (brand: string) =>
  `${brand} is not reachable right now, try again in a minute.`
export const stillUnreachable = (brand: string) =>
  `Still can't reach ${brand}. Your changes are kept in this browser; don't close the tab.`

export function errorCode(error: unknown): string {
  return errorBody(error).error ?? ''
}

export function isNetworkError(error: unknown): boolean {
  return !(error instanceof ApiError)
}

export function readableError(error: unknown, fallback: string): string {
  if (isUpgrading(error)) return updatingRetry(currentBrand().full)
  if (isTransient(error)) return unreachableRetry(currentBrand().full)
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
    create: (body: {
      artifact_id?: string | null
      page_id?: string | null
      parent_working_copy_id?: string | null
      title?: string | null
      mode?: EditorMode
    }) => unwrap(api.POST('/api/artifacts/working-copies', { body })),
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
            expected_revision: expectedRevision,
          },
        }),
      ),
    remove: async (id: string, expectedRevision?: number): Promise<void> => {
      await unwrap(
        api.DELETE('/api/artifacts/working-copies/{working_copy_id}', {
          params: {
            path: { working_copy_id: id },
            query: expectedRevision === undefined ? {} : { expected_revision: expectedRevision },
          } as never,
        }),
      )
    },
    publish: (
      id: string,
      body: {
        revision: number
        summary?: string | null
        keywords?: string[] | null
        snapshot_cover?: string
        initiating_page?: { working_copy_id: string; revision: number }
      },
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
    rebase: (
      id: string,
      body: {
        to_version: number
        expected_revision: number
        markdown?: string
        title?: string
      },
    ) =>
      unwrap(
        api.POST('/api/artifacts/working-copies/{working_copy_id}/rebase', {
          ...workingCopyPath(id),
          body,
        }),
      ),
    assist: (id: string, body: AssistRequest, signal?: AbortSignal) =>
      unwrap(
        api.POST('/api/artifacts/working-copies/{working_copy_id}/assist', {
          ...workingCopyPath(id),
          body,
          signal,
        }),
      ),
    assistSlides: (id: string, body: SlidesRequest, signal?: AbortSignal) =>
      unwrap(
        api.POST('/api/artifacts/working-copies/{working_copy_id}/assist/slides', {
          ...workingCopyPath(id),
          body,
          signal,
        }),
      ),
    assistSummary: (id: string, body: SummaryRequest, signal?: AbortSignal) =>
      unwrap(
        api.POST('/api/artifacts/working-copies/{working_copy_id}/assist/summary', {
          ...workingCopyPath(id),
          body,
          signal,
        }),
      ),
    assistDiagram: (id: string, body: DiagramRequest, signal?: AbortSignal) =>
      unwrap(
        api.POST('/api/artifacts/working-copies/{working_copy_id}/assist/diagram', {
          ...workingCopyPath(id),
          body,
          signal,
        }),
      ),
    assistMessage: (id: string, body: MessageRequest, signal?: AbortSignal) =>
      unwrap(
        api.POST('/api/artifacts/working-copies/{working_copy_id}/assist/message', {
          ...workingCopyPath(id),
          body,
          signal,
        }),
      ),
    assistOutcome: (
      id: string,
      turnId: string,
      outcome: AssistOutcome,
      generation?: number | null,
    ) =>
      unwrap(
        api.POST('/api/artifacts/working-copies/{working_copy_id}/assist/{turn_id}/outcome', {
          params: { path: { working_copy_id: id, turn_id: turnId } },
          body: {
            outcome,
            ...(generation === null || generation === undefined
              ? {}
              : { conversation_generation: generation }),
          },
        }),
      ),
    assistChat: (id: string) =>
      unwrap(
        api.GET('/api/artifacts/working-copies/{working_copy_id}/assist/chat', {
          ...workingCopyPath(id),
        }),
      ),
    clearAssistChat: (id: string) =>
      unwrap(
        api.DELETE('/api/artifacts/working-copies/{working_copy_id}/assist/chat', {
          ...workingCopyPath(id),
        }),
      ),
    versions: (artifactId: string) =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/versions', {
          params: { path: { artifact_id: artifactId } } as never,
        }),
      ),
    versionText: async (artifactId: string, version: number) => {
      const pages: { content: string; title?: string | null; representation: string }[] = []
      let offset: number | null = 0
      while (offset !== null) {
        const page: {
          content: string
          title?: string | null
          representation: string
          next_offset?: number | null
        } = await unwrap(
          api.GET('/api/artifacts/{artifact_id}/content', {
            params: {
              path: { artifact_id: artifactId },
              query: { version, representation: 'source', offset, limit: 200000 },
            } as never,
          }),
        )
        pages.push(page)
        offset = page.next_offset ?? null
      }
      return {
        text: pages.map((page) => page.content).join(''),
        title: pages[0]?.title ?? null,
        representation: pages[0]?.representation ?? '',
      }
    },
    pages: async (artifactId: string): Promise<{ rows: PageItem[]; withTrashed: boolean }> => {
      const read = async (includeTrashed: boolean) =>
        (
          await unwrap(
            api.GET('/api/artifacts/{artifact_id}/pages', {
              params: {
                path: { artifact_id: artifactId },
                query: { include_trashed: includeTrashed },
              },
            }),
          )
        ).data
      try {
        return { rows: await read(true), withTrashed: true }
      } catch (error) {
        if (!(error instanceof ApiError) || error.status !== 403) throw error
        return { rows: await read(false), withTrashed: false }
      }
    },
    createPage: (
      artifactId: string,
      body: { title: string; markdown: string; parent_page_id?: string | null },
    ) =>
      unwrap(
        api.POST('/api/artifacts/{artifact_id}/pages', {
          params: { path: { artifact_id: artifactId } },
          body,
        }),
      ),
    movePage: (
      artifactId: string,
      pageId: string,
      body: { parent_page_id: string | null; position?: number },
    ) =>
      unwrap(
        api.POST('/api/artifacts/{artifact_id}/pages/{page_id}/move', {
          params: { path: { artifact_id: artifactId, page_id: pageId } },
          body,
        }),
      ),
    pageVersions: async (artifactId: string, pageId: string) =>
      (
        await unwrap(
          api.GET('/api/artifacts/{artifact_id}/pages/{page_id}/versions', {
            params: { path: { artifact_id: artifactId, page_id: pageId } },
          }),
        )
      ).data,
    pageChunk: (artifactId: string, pageId: string, version: number, offset: number) =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/pages/{page_id}/content', {
          params: {
            path: { artifact_id: artifactId, page_id: pageId },
            query: { version, offset, limit: 200000, representation: 'source_markdown' },
          },
        }),
      ),
    spaceMembers: (artifactId: string) =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/space-members', {
          params: { path: { artifact_id: artifactId } },
        }),
      ),
    spaces: (artifactId: string) =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/spaces', {
          params: { path: { artifact_id: artifactId } },
        }),
      ),
    homeMode: async (artifactId: string) =>
      (
        await unwrap(
          api.GET('/api/artifacts/{artifact_id}/space-curation', {
            params: { path: { artifact_id: artifactId } },
          }),
        )
      ).home_mode,
    openComments: (artifactId: string) =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/comments', {
          params: { path: { artifact_id: artifactId }, query: { status: 'open' } } as never,
        }),
      ),
    baseVersion: async (artifactId: string, version: number, pageId: string | null = null) => {
      if (pageId !== null) {
        const rows = await unwrap(
          api.GET('/api/artifacts/{artifact_id}/pages/{page_id}/versions', {
            params: { path: { artifact_id: artifactId, page_id: pageId } },
          }),
        )
        return (rows.data.find((row) => row.number === version) ?? {}) as {
          summary?: string | null
          keywords?: string[] | null
        }
      }
      return (await unwrap(
        api.GET('/api/artifacts/{artifact_id}/versions/{number}', {
          params: { path: { artifact_id: artifactId, number: version } } as never,
        }),
      )) as { summary?: string | null; keywords?: string[] | null }
    },
  }
}

export type EditorApi = ReturnType<typeof editorApi>
