import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { ObjectDetailSearch, SemanticObjectDetail } from './types'

export function semanticObjectApi(api: ApiClient) {
  return {
    get: (
      slug: string,
      object_id: string,
      search: ObjectDetailSearch,
    ): Promise<SemanticObjectDetail> =>
      unwrap(
        api.GET('/api/semantic-models/{slug}/objects/{object_id}', {
          params: {
            path: { slug, object_id },
            query: { model_id: search.model_id },
          },
        }),
      ),
  }
}
