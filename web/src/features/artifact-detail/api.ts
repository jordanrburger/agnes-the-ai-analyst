import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type ArtifactDetail = components['schemas']['ArtifactDetail']
export type PageContext = components['schemas']['ArtifactPageContext']
export type ArtifactVersion = components['schemas']['ArtifactVersion']
export type VersionsResponse = components['schemas']['ArtifactVersionsResponse']
export type DiffJson = components['schemas']['ArtifactDiffJson']
export type TagCount = components['schemas']['ArtifactTagCount']

const fill = (pathname: string, values: Record<string, string>) =>
  Object.entries(values).reduce(
    (out, [key, value]) => out.replace(`{${key}}`, encodeURIComponent(value)),
    pathname,
  )
const path = (id: string) => ({
  pathSerializer: (pathname: string) => fill(pathname, { artifact_id: id }),
})
const versionPath = (id: string, number: number) => ({
  params: { path: { number } },
  pathSerializer: (pathname: string) => fill(pathname, { artifact_id: id, number: String(number) }),
})

export const KEYS = {
  detail: (id: string) => ['artifact-detail', id] as const,
  context: (id: string) => ['artifact-detail', id, 'context'] as const,
  versions: (id: string) => ['artifact-detail', id, 'versions'] as const,
  tagCounts: ['artifact-detail', 'tag-counts'] as const,
}

export const artifactDetailApi = (api: ApiClient) => ({
  detail: (id: string): Promise<ArtifactDetail> =>
    unwrap(api.GET('/api/artifacts/{artifact_id}', path(id))),
  context: (id: string): Promise<PageContext> =>
    unwrap(api.GET('/api/artifacts/{artifact_id}/page-context', path(id))),
  versions: (id: string): Promise<VersionsResponse> =>
    unwrap(api.GET('/api/artifacts/{artifact_id}/versions', path(id))),
  tagCounts: async (): Promise<TagCount[]> => (await unwrap(api.GET('/api/artifacts/tags'))).data,
  setTags: (id: string, body: { add?: string[]; remove?: string[] }) =>
    unwrap(api.PUT('/api/artifacts/{artifact_id}/tags', { ...path(id), body })),
  rename: (id: string, title: string) =>
    unwrap(api.PATCH('/api/artifacts/{artifact_id}', { ...path(id), body: { title } })),
  restore: (id: string) => unwrap(api.POST('/api/artifacts/{artifact_id}/restore', path(id))),
  trash: async (id: string) => {
    await unwrap(api.DELETE('/api/artifacts/{artifact_id}', path(id)))
  },
  purge: async (id: string) => {
    await unwrap(api.DELETE('/api/artifacts/{artifact_id}/purge', path(id)))
  },
  rotateLink: (id: string) =>
    unwrap(api.POST('/api/artifacts/{artifact_id}/rotate-link', path(id))),
  setPassword: (id: string, password: string) =>
    unwrap(api.PUT('/api/artifacts/{artifact_id}/password', { ...path(id), body: { password } })),
  clearPassword: async (id: string) => {
    await unwrap(api.DELETE('/api/artifacts/{artifact_id}/password', path(id)))
  },
  makeCurrent: (id: string, number: number) =>
    unwrap(
      api.PUT('/api/artifacts/{artifact_id}/head', {
        ...path(id),
        body: { mode: 'pinned', number },
      }),
    ),
  deleteVersion: async (id: string, number: number) => {
    await unwrap(
      api.DELETE('/api/artifacts/{artifact_id}/versions/{number}', versionPath(id, number)),
    )
  },
  saveSummary: (
    id: string,
    number: number,
    body: { summary?: string | null; keywords?: string[]; suggestion_token?: string | null },
  ) =>
    unwrap(
      api.PATCH('/api/artifacts/{artifact_id}/versions/{number}/summary', {
        ...versionPath(id, number),
        body,
      }),
    ),
  suggestSummary: (id: string, number: number) =>
    unwrap(
      api.POST(
        '/api/artifacts/{artifact_id}/versions/{number}/summary/suggest',
        versionPath(id, number),
      ),
    ),
  diff: (id: string, from: number, to: number): Promise<DiffJson> =>
    unwrap(
      api.GET('/api/artifacts/{artifact_id}/diff/{spec}', {
        pathSerializer: (pathname: string) =>
          fill(pathname, { artifact_id: id, spec: `${from}..${to}` }),
        params: { path: { spec: `${from}..${to}` }, query: { fmt: 'json' } },
      }),
    ),
  embedCodes: (id: string, versions: number[]) =>
    unwrap(
      api.POST('/api/artifacts/{artifact_id}/embed-codes', {
        params: { path: { artifact_id: id } },
        body: { versions, purpose: 'embed' },
      }),
    ),
  openEditor: (id: string) =>
    unwrap(api.POST('/api/artifacts/working-copies', { body: { artifact_id: id } })),
})

export type ArtifactDetailApi = ReturnType<typeof artifactDetailApi>
