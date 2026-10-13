import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { ApiError, unwrap } from '../../api/errors'
import type {
  ArtifactListPage,
  ArtifactPatch,
  ArtifactWatchData,
  FacetQuery,
  Facets,
  ListQuery,
} from './types'

export const NEW_ARTIFACT_PATH = '/artifacts?new=1'
export const NEW_REPORT_PROMPT =
  'Build a decision report from the Agnes report starter. A decision report brings together a decision, the numbers supporting it, and the next action. First discover the catalog entries I can read and suggest decisions from them, naming the metric behind each suggestion, then ask me which decision to report on. Read the starter with artifact_starter_get, publish it with artifact_create (starter "report"), replace every "not configured" number with a query on approved data, switch the report to viewer data (each reader sees the numbers their own access allows; use shared data only if I name a service account covering the audience) and give me the link.'
export const NEW_REPORT_PATH = `/chat?q=${encodeURIComponent(NEW_REPORT_PROMPT)}`
export const WATCHES_PATH = '/me/artifact-watches'

const CONTENT_SYSTEMS_PAGE = 200

export const KEYS = {
  all: ['artifacts-filters'] as const,
  list: (query: ListQuery) => ['artifacts-filters', 'list', query] as const,
  facets: (query: FacetQuery) => ['artifacts-filters', 'facets', query] as const,
  designSystems: ['artifacts-filters', 'design-systems'] as const,
  contentSystems: ['artifacts-filters', 'content-systems'] as const,
  contentSystem: (ref: string) => ['artifacts-filters', 'content-system', ref] as const,
  versions: (id: string) => ['artifacts-filters', 'versions', id] as const,
  one: (id: string) => ['artifacts-filters', 'one', id] as const,
  shares: (id: string) => ['artifacts-filters', 'shares', id] as const,
  shareGroups: ['artifacts-filters', 'share-groups'] as const,
  people: (q: string) => ['artifacts-filters', 'people', q] as const,
  comments: (id: string) => ['artifacts-filters', 'comments', id] as const,
  designSystemExamples: ['artifacts-filters', 'design-system-examples'] as const,
}

export function isNoDefaultChannel(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.status === 409 &&
    error.message.includes('no_default_channel')
  )
}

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
      unwrap(api.PUT('/api/artifacts/{artifact_id}/tags', { ...artifactPath(id), body })),
    patch: (id: string, body: ArtifactPatch) =>
      unwrap(api.PATCH('/api/artifacts/{artifact_id}', { ...artifactPath(id), body })),
    trash: async (id: string): Promise<void> => {
      await unwrap(api.DELETE('/api/artifacts/{artifact_id}', artifactPath(id)))
    },
    restore: (id: string) =>
      unwrap(api.POST('/api/artifacts/{artifact_id}/restore', artifactPath(id))),
    watch: (id: string): Promise<ArtifactWatchData> =>
      unwrap(
        api.POST('/api/artifacts/{artifact_id}/watches', {
          ...artifactPath(id),
          body: { events: ['version', 'comment'] },
        }),
      ),
    unwatch: async (id: string): Promise<void> => {
      const mine = await unwrap(api.GET('/api/artifacts/{artifact_id}/watches', artifactPath(id)))
      for (const watch of mine.data) {
        await unwrap(
          api.DELETE('/api/artifacts/{artifact_id}/watches/{watch_id}', {
            params: { path: { artifact_id: id, watch_id: watch.id } } as never,
          }),
        )
      }
    },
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
    designSystems: () => unwrap(api.GET('/api/design-systems')),
    contentSystems: async () => {
      const byRef = new Map<string, components['schemas']['ContentSystemSummary']>()
      for (let offset = 0; ; offset += CONTENT_SYSTEMS_PAGE) {
        const page = await unwrap(
          api.GET('/api/content-systems', {
            params: { query: { limit: CONTENT_SYSTEMS_PAGE, offset } },
          }),
        )
        const before = byRef.size
        for (const row of page.content_systems) byRef.set(row.ref, row)
        if (page.content_systems.length < CONTENT_SYSTEMS_PAGE || byRef.size === before) break
      }
      return { content_systems: [...byRef.values()] }
    },
    contentSystem: (ref: string) =>
      unwrap(
        api.GET('/api/content-systems/{ref}', {
          params: { path: { ref } },
          pathSerializer: (pathname) =>
            pathname.replace('{ref}', ref.split('/').map(encodeURIComponent).join('/')),
        }),
      ),
    createDesignSystem: (body: { slug: string; name: string; description?: string | null }) =>
      unwrap(api.POST('/api/design-systems', { body })),
    designSystemExamples: () => unwrap(api.GET('/api/admin/design-systems/examples')),
    importDesignSystemExamples: () => unwrap(api.POST('/api/admin/design-systems/import-examples')),
    importContentSystemExamples: () =>
      unwrap(api.POST('/api/admin/content-systems/import-examples')),
  }
}

export type FiltersApi = ReturnType<typeof artifactsFiltersApi>
