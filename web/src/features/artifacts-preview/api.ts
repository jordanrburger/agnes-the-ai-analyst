import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type {
  ArtifactListPage,
  ArtifactPatch,
  ArtifactWatchData,
  FacetQuery,
  Facets,
  ListQuery,
  PreviewFeedback,
  PreviewState,
} from './types'

export const PREVIEW_KEY = 'artifacts-list'
export const BANNER_DISMISSAL_KEY = 'agnes.preview_banner.artifacts-list.v1'
export const FINAL_SECTION_LIMIT = 5
export const DRAFT_PAGE_LIMIT = 25
export const MAX_COMMENT = 2000
export const WATCH_CHANNELS_PATH = '/me/artifact-watches'

export function isNoDefaultChannel(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.status === 409 &&
    error.message.includes('no_default_channel')
  )
}

export const KEYS = {
  all: ['artifacts-preview'] as const,
  list: (query: ListQuery) => ['artifacts-preview', 'list', query] as const,
  facets: (query: FacetQuery) => ['artifacts-preview', 'facets', query] as const,
  detail: (id: string) => ['artifacts-preview', 'detail', id] as const,
  state: ['artifacts-preview', 'state'] as const,
}

function artifactPath(id: string, watchId?: string): never {
  return { path: watchId ? { artifact_id: id, watch_id: watchId } : { artifact_id: id } } as never
}

export function artifactsPreviewApi(api: ApiClient) {
  return {
    list: (query: ListQuery): Promise<ArtifactListPage> =>
      unwrap(api.GET('/api/artifacts', { params: { query } })),
    facets: (query: FacetQuery): Promise<Facets> =>
      unwrap(api.GET('/api/artifacts/facets', { params: { query } })),
    one: async (id: string): Promise<ArtifactListPage['data'][number] | null> => {
      const page = await unwrap(
        api.GET('/api/artifacts', {
          params: { query: { id, include_trashed: true, limit: 1 } },
        }),
      )
      return page.data[0] ?? null
    },
    setTags: (id: string, body: { add?: string[]; remove?: string[] }) =>
      unwrap(
        api.PUT('/api/artifacts/{artifact_id}/tags', {
          params: artifactPath(id),
          body,
        }),
      ),
    patch: (id: string, body: ArtifactPatch) =>
      unwrap(api.PATCH('/api/artifacts/{artifact_id}', { params: artifactPath(id), body })),
    trash: async (id: string): Promise<void> => {
      await unwrap(api.DELETE('/api/artifacts/{artifact_id}', { params: artifactPath(id) }))
    },
    restore: (id: string) =>
      unwrap(api.POST('/api/artifacts/{artifact_id}/restore', { params: artifactPath(id) })),
    watch: (id: string): Promise<ArtifactWatchData> =>
      unwrap(
        api.POST('/api/artifacts/{artifact_id}/watches', {
          params: artifactPath(id),
          body: { events: ['version', 'comment'] },
        }),
      ),
    unwatch: async (id: string): Promise<void> => {
      const mine = await unwrap(
        api.GET('/api/artifacts/{artifact_id}/watches', { params: artifactPath(id) }),
      )
      for (const watch of mine.data) {
        await unwrap(
          api.DELETE('/api/artifacts/{artifact_id}/watches/{watch_id}', {
            params: artifactPath(id, watch.id),
          }),
        )
      }
    },
    previewState: (): Promise<PreviewState> =>
      unwrap(api.GET('/api/ui-previews/{key}', { params: { path: { key: PREVIEW_KEY } } })),
    recordVisit: (): Promise<PreviewState> =>
      unwrap(api.POST('/api/ui-previews/{key}/visit', { params: { path: { key: PREVIEW_KEY } } })),
    sendFeedback: (body: { vote: -1 | 1; comment?: string | null }) =>
      unwrap(
        api.PUT('/api/ui-previews/{key}/feedback', {
          params: { path: { key: PREVIEW_KEY } },
          body,
        }),
      ),
  }
}

export type PreviewApi = ReturnType<typeof artifactsPreviewApi>
export type { PreviewFeedback }
