import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { DocumentationList } from './types'

export function documentationApi(api: ApiClient) {
  return {
    list: (q?: string): Promise<DocumentationList> =>
      unwrap(api.GET('/api/documentation', { params: { query: { q, limit: 100 } } })),
  }
}
