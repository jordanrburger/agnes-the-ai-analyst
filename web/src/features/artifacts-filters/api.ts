import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { artifactsPreviewApi } from '../artifacts-preview/api'
import type { FacetQuery, ListQuery, PreviewState } from '../artifacts-preview/types'

export const FILTERS_PREVIEW_KEY = 'artifacts-filters'
export const NEW_ARTIFACT_PATH = '/artifacts?new=1'
export const WATCHES_PATH = '/me/artifact-watches'

export const KEYS = {
  all: ['artifacts-filters'] as const,
  list: (query: ListQuery) => ['artifacts-filters', 'list', query] as const,
  facets: (query: FacetQuery) => ['artifacts-filters', 'facets', query] as const,
  state: ['artifacts-filters', 'state'] as const,
  designSystems: ['artifacts-filters', 'design-systems'] as const,
  contentSystems: ['artifacts-filters', 'content-systems'] as const,
  versions: (id: string) => ['artifacts-filters', 'versions', id] as const,
  one: (id: string) => ['artifacts-filters', 'one', id] as const,
  shares: (id: string) => ['artifacts-filters', 'shares', id] as const,
  shareGroups: ['artifacts-filters', 'share-groups'] as const,
  people: (q: string) => ['artifacts-filters', 'people', q] as const,
  comments: (id: string) => ['artifacts-filters', 'comments', id] as const,
  designSystemExamples: ['artifacts-filters', 'design-system-examples'] as const,
}

const keyPath = { params: { path: { key: FILTERS_PREVIEW_KEY } } }

export type ShareLevel = 'read' | 'contribute' | 'manage'

export interface ShareState {
  group_ids?: string[]
  levels?: Record<string, string> | null
  users?: { user_id: string; email?: string | null; name?: string | null; level: string }[] | null
}

export interface SharesUpdate {
  group_ids?: string[]
  levels?: Record<string, ShareLevel>
  users?: { email: string; level: ShareLevel }[]
  remove_group_ids?: string[]
}

export interface ShareGroup {
  id: string
  name: string
  is_everyone: boolean
}

export interface PersonMatch {
  user_id: string
  email: string
  name?: string | null
}

const artifactPath = (id: string) => ({ params: { path: { artifact_id: id } } as never })
const sharePath = (id: string) => ({
  params: { path: { resource_type: 'artifact', resource_id: id } } as never,
})

export function artifactsFiltersApi(api: ApiClient) {
  const base = artifactsPreviewApi(api)
  return {
    list: base.list,
    facets: base.facets,
    watch: base.watch,
    unwatch: base.unwatch,
    patch: base.patch,
    trash: base.trash,
    restore: base.restore,
    one: base.one,
    setTags: base.setTags,
    rename: (id: string, title: string) =>
      unwrap(
        api.PATCH('/api/artifacts/{artifact_id}', {
          params: { path: { artifact_id: id } } as never,
          body: { title },
        }),
      ),
    versions: (id: string) =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/versions', {
          params: { path: { artifact_id: id } } as never,
        }),
      ),
    /** A one-time, read-only code that lets this page frame one version on
     *  the reader host (the same mint the version compare view uses). */
    embedCode: async (id: string, version: number): Promise<string | null> => {
      const res = (await unwrap(
        api.POST('/api/artifacts/{artifact_id}/embed-codes', {
          ...artifactPath(id),
          body: { versions: [version] } as never,
        }),
      )) as { codes?: Record<string, string> }
      return res.codes?.[String(version)] ?? null
    },
    openComments: (id: string) =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/comments', {
          params: { path: { artifact_id: id }, query: { status: 'open' } } as never,
        }),
      ),
    shares: (id: string): Promise<ShareState> =>
      unwrap(api.GET('/api/sharing/{resource_type}/{resource_id}', sharePath(id))),
    setShares: (id: string, body: SharesUpdate): Promise<ShareState> =>
      unwrap(
        api.PUT('/api/sharing/{resource_type}/{resource_id}', {
          ...sharePath(id),
          body: body as never,
        }),
      ),
    shareGroups: (): Promise<ShareGroup[]> => unwrap(api.GET('/api/sharing/groups')),
    searchPeople: (q: string): Promise<{ data: PersonMatch[] }> =>
      unwrap(api.GET('/api/artifacts/people', { params: { query: { q, limit: 8 } } })),
    setAudience: (id: string, audience: 'everyone' | 'shared') =>
      unwrap(
        api.PATCH('/api/artifacts/{artifact_id}', {
          ...artifactPath(id),
          body: { instance_audience: audience },
        }),
      ),
    setVisibility: (id: string, visibility: 'public' | 'instance') =>
      unwrap(
        api.PUT('/api/artifacts/{artifact_id}/visibility', {
          ...artifactPath(id),
          body: { visibility },
        }),
      ),
    setPassword: (id: string, password: string) =>
      unwrap(
        api.PUT('/api/artifacts/{artifact_id}/password', {
          ...artifactPath(id),
          body: { password },
        }),
      ),
    clearPassword: (id: string) =>
      unwrap(api.DELETE('/api/artifacts/{artifact_id}/password', artifactPath(id))),
    previewState: (): Promise<PreviewState> => unwrap(api.GET('/api/ui-previews/{key}', keyPath)),
    recordVisit: (): Promise<PreviewState> =>
      unwrap(api.POST('/api/ui-previews/{key}/visit', keyPath)),
    sendFeedback: (body: { vote: -1 | 1; comment?: string | null }) =>
      unwrap(api.PUT('/api/ui-previews/{key}/feedback', { ...keyPath, body })),
    designSystems: () => unwrap(api.GET('/api/design-systems')),
    contentSystems: () => unwrap(api.GET('/api/content-systems')),
    createDesignSystem: (body: { slug: string; name: string; description?: string | null }) =>
      unwrap(api.POST('/api/design-systems', { body })),
    designSystemExamples: () => unwrap(api.GET('/api/admin/design-systems/examples')),
    importDesignSystemExamples: () => unwrap(api.POST('/api/admin/design-systems/import-examples')),
  }
}

export type FiltersApi = ReturnType<typeof artifactsFiltersApi>
