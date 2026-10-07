import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { RequestsSummary } from './types'

export function adminRequestsApi(api: ApiClient) {
  return {
    summary: (): Promise<RequestsSummary> => unwrap(api.GET('/api/admin/requests/summary')),
  }
}
