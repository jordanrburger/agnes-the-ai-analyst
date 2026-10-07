import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { DocumentationList } from './types'

export const SEARCH_LIMIT = 50
export const BROWSE_LIMIT = 100

export function documentationApi(api: ApiClient) {
  return {
    list: (q?: string): Promise<DocumentationList> =>
      unwrap(
        api.GET('/api/documentation', {
          params: { query: { q, limit: q ? SEARCH_LIMIT : BROWSE_LIMIT } },
        }),
      ),
  }
}
