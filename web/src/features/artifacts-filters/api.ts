import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { artifactsPreviewApi } from '../artifacts-preview/api'
import type { FacetQuery, ListQuery, PreviewState } from '../artifacts-preview/types'

export const FILTERS_PREVIEW_KEY = 'artifacts-filters'
export const NEW_ARTIFACT_PATH = '/artifacts?new=1'
export const DESIGN_SYSTEMS_PATH = '/artifacts/design-systems'
export const WATCHES_PATH = '/me/artifact-watches'

export const KEYS = {
  all: ['artifacts-filters'] as const,
  list: (query: ListQuery) => ['artifacts-filters', 'list', query] as const,
  facets: (query: FacetQuery) => ['artifacts-filters', 'facets', query] as const,
  state: ['artifacts-filters', 'state'] as const,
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
    previewState: (): Promise<PreviewState> => unwrap(api.GET('/api/ui-previews/{key}', keyPath)),
    recordVisit: (): Promise<PreviewState> =>
      unwrap(api.POST('/api/ui-previews/{key}/visit', keyPath)),
    sendFeedback: (body: { vote: -1 | 1; comment?: string | null }) =>
      unwrap(api.PUT('/api/ui-previews/{key}/feedback', { ...keyPath, body })),
  }
}

export type FiltersApi = ReturnType<typeof artifactsFiltersApi>
