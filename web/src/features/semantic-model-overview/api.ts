import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { OverviewTab, SemanticModelOverview } from './types'

export function semanticOverviewApi(api: ApiClient) {
  return {
    get: (
      slug: string,
      query: { tab: OverviewTab; q?: string; model_id?: string },
    ): Promise<SemanticModelOverview> =>
      unwrap(
        api.GET('/api/semantic-models/{slug}/overview', {
          params: { path: { slug }, query },
        }),
      ),
    registryTables: async () => {
      const body = await unwrap(api.GET('/api/admin/registry'))
      return body?.tables ?? []
    },
    linkDataset: (modelId: string, dataset: string, tableId: string) =>
      unwrap(
        api.PUT('/api/admin/semantic-dataset-links', {
          params: { query: { model_id: modelId, dataset } },
          body: { table_id: tableId },
        }),
      ),
    unlinkDataset: (modelId: string, dataset: string) =>
      unwrap(
        api.DELETE('/api/admin/semantic-dataset-links', {
          params: { query: { model_id: modelId, dataset } },
        }),
      ),
    detach: (modelRef: string) =>
      unwrap(
        api.POST('/api/admin/semantic-models/{model_id}/detach', {
          params: { path: { model_id: modelRef } },
          body: { confirm_detach: true },
        }),
      ),
    reattach: (modelRef: string) =>
      unwrap(
        api.POST('/api/admin/semantic-models/{model_id}/reattach', {
          params: { path: { model_id: modelRef } },
          body: { confirm_reattach: true },
        }),
      ),
  }
}
