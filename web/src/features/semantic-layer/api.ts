import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { SemanticLayerList } from './types'

export function semanticLayerApi(api: ApiClient) {
  return {
    list: (sourceRef?: string): Promise<SemanticLayerList> =>
      unwrap(
        api.GET('/api/semantic-layer/overview', {
          params: { query: sourceRef ? { source_ref: sourceRef } : {} },
        }),
      ),
  }
}
