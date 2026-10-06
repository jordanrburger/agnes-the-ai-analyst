import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { CatalogTableDetail } from './types'

export function tableDetailApi(api: ApiClient) {
  return {
    get: (table_id: string): Promise<CatalogTableDetail> =>
      unwrap(api.GET('/api/catalog/tables/{table_id}', { params: { path: { table_id } } })),
  }
}
