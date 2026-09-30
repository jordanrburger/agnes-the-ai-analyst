import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { AdminToken } from './types'

export function adminTokensApi(api: ApiClient) {
  return {
    list: (): Promise<AdminToken[]> => unwrap(api.GET('/auth/admin/tokens')),
    revoke: (token_id: string) =>
      unwrap(api.DELETE('/auth/admin/tokens/{token_id}', { params: { path: { token_id } } })),
  }
}
