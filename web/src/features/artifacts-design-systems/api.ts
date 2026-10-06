import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type {
  DesignSystem,
  DesignSystemCreate,
  DesignSystemExample,
  DesignSystemsListResponse,
  ImportExamplesResponse,
} from './types'

export function designSystemsApi(api: ApiClient) {
  return {
    list: (): Promise<DesignSystemsListResponse> => unwrap(api.GET('/api/design-systems')),
    countContentSystems: async (): Promise<number> => {
      const { content_systems } = await unwrap(
        api.GET('/api/content-systems', { params: { query: { limit: 200 } } }),
      )
      return content_systems.length
    },
    create: (body: DesignSystemCreate): Promise<DesignSystem> =>
      unwrap(api.POST('/api/design-systems', { body })),
    listExamples: async (): Promise<DesignSystemExample[]> => {
      const { data } = await unwrap(api.GET('/api/admin/design-systems/examples'))
      return data
    },
    importExamples: (): Promise<ImportExamplesResponse> =>
      unwrap(api.POST('/api/admin/design-systems/import-examples')),
  }
}
