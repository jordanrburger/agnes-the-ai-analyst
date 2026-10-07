import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { SourceDetail } from './types'

export function connectionDetailApi(api: ApiClient) {
  return {
    get: (sourceId: string): Promise<SourceDetail> =>
      unwrap(
        api.GET('/api/mcp/passthrough/sources/{source_id}', {
          params: { path: { source_id: sourceId } },
        }),
      ),
  }
}
