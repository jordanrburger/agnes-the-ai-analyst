import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { DataPackagesOverview } from './types'

export function overviewApi(api: ApiClient) {
  return {
    get: (): Promise<DataPackagesOverview> => unwrap(api.GET('/api/admin/data-packages/overview')),
  }
}
