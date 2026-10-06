import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'

export const KEYS = {
  mine: (share: string) => ['artifact-access', 'mine', share] as const,
}

export function artifactAccessApi(api: ApiClient) {
  return {
    mine: (share: string) =>
      unwrap(
        api.GET('/api/artifacts/access-requests/mine', {
          params: { query: { share_id: share } },
        }),
      ),
    request: (share: string, message: string) =>
      unwrap(api.POST('/api/artifacts/access-requests', { body: { share_id: share, message } })),
  }
}
