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
  versions: (id: string) => ['artifacts-filters', 'versions', id] as const,
  one: (id: string) => ['artifacts-filters', 'one', id] as const,
  designSystemExamples: ['artifacts-filters', 'design-system-examples'] as const,
}

const keyPath = { params: { path: { key: FILTERS_PREVIEW_KEY } } }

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
    previewState: (): Promise<PreviewState> => unwrap(api.GET('/api/ui-previews/{key}', keyPath)),
    recordVisit: (): Promise<PreviewState> =>
      unwrap(api.POST('/api/ui-previews/{key}/visit', keyPath)),
    sendFeedback: (body: { vote: -1 | 1; comment?: string | null }) =>
      unwrap(api.PUT('/api/ui-previews/{key}/feedback', { ...keyPath, body })),
    designSystems: () => unwrap(api.GET('/api/design-systems')),
    createDesignSystem: (body: { slug: string; name: string; description?: string | null }) =>
      unwrap(api.POST('/api/design-systems', { body })),
    designSystemExamples: () => unwrap(api.GET('/api/admin/design-systems/examples')),
    importDesignSystemExamples: () => unwrap(api.POST('/api/admin/design-systems/import-examples')),
  }
}

export type FiltersApi = ReturnType<typeof artifactsFiltersApi>
