import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { AdminToken } from './types'

export const ADMIN_TOKENS_PAGE_SIZE = 1000

export async function listAllAdminTokens(api: ApiClient): Promise<AdminToken[]> {
  const byId = new Map<string, AdminToken>()
  for (let offset = 0; ; offset += ADMIN_TOKENS_PAGE_SIZE) {
    const page = await unwrap(
      api.GET('/auth/admin/tokens', {
        params: { query: { limit: ADMIN_TOKENS_PAGE_SIZE, offset } },
      }),
    )
    for (const token of page) byId.set(token.id, token)
    if (page.length < ADMIN_TOKENS_PAGE_SIZE) return [...byId.values()]
  }
}

export function adminTokensApi(api: ApiClient) {
  return {
    list: (): Promise<AdminToken[]> => listAllAdminTokens(api),
    revoke: (token_id: string) =>
      unwrap(api.DELETE('/auth/admin/tokens/{token_id}', { params: { path: { token_id } } })),
  }
}
