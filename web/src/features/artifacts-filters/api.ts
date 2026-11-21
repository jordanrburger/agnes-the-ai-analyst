import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { ApiError, unwrap } from '../../api/errors'
import { currentIdentity, responseMatchesIdentity } from '../../api/identityChange'
import { sessionFetch } from '../../api/sessionExpiry'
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
export const WATCHES_PATH = '/me/artifact-watches?from=artifacts'

const CONTENT_SYSTEMS_PAGE = 200
const DESIGN_SYSTEMS_PAGE = 200

type DesignSystemsList = components['schemas']['DesignSystemsListResponse']
type DesignSystemRow = DesignSystemsList['data'][number]

const newestFirst = (a: DesignSystemRow, b: DesignSystemRow) =>
  Date.parse(b.updated_at ?? '') - Date.parse(a.updated_at ?? '') ||
  (a.id < b.id ? -1 : a.id > b.id ? 1 : 0)

export async function listAllDesignSystems(api: ApiClient): Promise<DesignSystemsList> {
  const page = (after?: string) =>
    unwrap(
      api.GET('/api/design-systems', {
        params: { query: { order: 'id', limit: DESIGN_SYSTEMS_PAGE, after } },
      }),
    )
  const first = await page()
  const rows = [...first.data]
  let last = first.data
  let cursor = last.at(-1)?.id
  const seen = new Set(rows.map((row) => row.id))
  while (cursor && last.length >= DESIGN_SYSTEMS_PAGE) {
    last = (await page(cursor)).data
    const fresh = last.filter((row) => !seen.has(row.id))
    if (last.length && !fresh.length)
      throw new Error('The server did not page the design system list; reload the page.')
    for (const row of fresh) seen.add(row.id)
    rows.push(...fresh)
    cursor = last.at(-1)?.id
  }
  return { ...first, data: rows.sort(newestFirst) }
}

export const KEYS = {
  all: ['artifacts-filters'] as const,
  list: (query: ListQuery) => ['artifacts-filters', 'list', query] as const,
  facets: (query: FacetQuery) => ['artifacts-filters', 'facets', query] as const,
  designSystems: ['artifacts-filters', 'design-systems'] as const,
  designSystem: (ref: string) => ['artifacts-filters', 'design-system', ref] as const,
  contentSystems: ['artifacts-filters', 'content-systems'] as const,
  contentSystem: (ref: string) => ['artifacts-filters', 'content-system', ref] as const,
  designSystemExamples: ['artifacts-filters', 'design-system-examples'] as const,
  superAdmins: ['artifacts-filters', 'super-admins'] as const,
}

export function isNoDefaultChannel(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.status === 409 &&
    error.message.includes('no_default_channel')
  )
}

const artifactPath = (id: string) => ({ params: { path: { artifact_id: id } } as never })

declare global {
  interface Window {
    __agnesArtifactsFirstPage?: {
      url: string
      identity: string
      response: Promise<Response | null>
    }
  }
}

function takeFirstPage(): ((request: Request) => Promise<Response>) | undefined {
  const first = typeof window !== 'undefined' ? window.__agnesArtifactsFirstPage : undefined
  if (!first) return
  delete window.__agnesArtifactsFirstPage
  if (
    window.location.pathname !== '/artifacts' ||
    window.location.search ||
    currentIdentity() !== first.identity
  )
    return

  return async (request) => {
    if (request.url === first.url && !request.headers.has('Authorization')) {
      const response = await first.response
      if (response?.ok && responseMatchesIdentity(response, first.identity)) return response
    }
    return sessionFetch(request)
  }
}

export function artifactsFiltersApi(api: ApiClient) {
  return {
    list: (query: ListQuery): Promise<ArtifactListPage> =>
      unwrap(api.GET('/api/artifacts', { params: { query }, fetch: takeFirstPage() })),
    prepareList: async (
      query: ListQuery,
      identity: string,
      signal: AbortSignal,
    ): Promise<ArtifactListPage> => {
      const result = await api.GET('/api/artifacts', {
        params: { query },
        cache: 'no-store',
        signal,
      })
      if (!responseMatchesIdentity(result.response, identity))
        throw new Error('Artifact list identity changed')
      return unwrap(Promise.resolve(result))
    },
    facets: (query: FacetQuery): Promise<Facets> =>
      unwrap(api.GET('/api/artifacts/facets', { params: { query } })),
    setTags: (id: string, body: { add?: string[]; remove?: string[] }) =>
      unwrap(api.PUT('/api/artifacts/{artifact_id}/tags', { ...artifactPath(id), body })),
    patch: (id: string, body: ArtifactPatch) =>
      unwrap(api.PATCH('/api/artifacts/{artifact_id}', { ...artifactPath(id), body })),
    trash: async (id: string): Promise<void> => {
      await unwrap(api.DELETE('/api/artifacts/{artifact_id}', artifactPath(id)))
    },
    spaceMembers: (id: string): Promise<{ data: { id: string; title: string }[] }> =>
      unwrap(api.GET('/api/artifacts/{artifact_id}/space-members', artifactPath(id))) as Promise<{
        data: { id: string; title: string }[]
      }>,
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
    embedCode: async (id: string, version: number): Promise<string | null> => {
      const res = (await unwrap(
        api.POST('/api/artifacts/{artifact_id}/embed-codes', {
          ...artifactPath(id),
          body: { versions: [version] } as never,
        }),
      )) as { codes?: Record<string, string> }
      return res.codes?.[String(version)] ?? null
    },
    designSystems: () => listAllDesignSystems(api),
    designSystem: (ref: string) =>
      unwrap(api.GET('/api/design-systems/{ref}', { params: { path: { ref } } })),
    superAdmins: () => unwrap(api.GET('/api/me/super-admins')),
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
