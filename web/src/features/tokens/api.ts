import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { AdminToken } from './types'

export const ADMIN_TOKENS_PAGE_SIZE = 1000
const PAGE_OVERLAP = 50
const LOAD_ATTEMPTS = 3

export async function listAllAdminTokens(api: ApiClient, userId?: string): Promise<AdminToken[]> {
  const page = (offset: number) =>
    unwrap(
      api.GET('/auth/admin/tokens', {
        params: { query: { limit: ADMIN_TOKENS_PAGE_SIZE, offset, user_id: userId } },
      }),
    )
  for (let attempt = 0; attempt < LOAD_ATTEMPTS; attempt++) {
    const byId = new Map<string, AdminToken>()
    let offset = 0
    let anchors: Set<string> | undefined
    for (;;) {
      const rows = await page(offset)
      if (anchors && !rows.some((token) => anchors?.has(token.id))) break
      for (const token of rows) byId.set(token.id, token)
      if (rows.length < ADMIN_TOKENS_PAGE_SIZE) return [...byId.values()]
      anchors = new Set(rows.slice(-PAGE_OVERLAP).map((token) => token.id))
      offset += ADMIN_TOKENS_PAGE_SIZE - PAGE_OVERLAP
    }
  }
  throw new Error('The token list kept changing while it loaded. Try again.')
}

export function adminTokensApi(api: ApiClient) {
  return {
    list: (): Promise<AdminToken[]> => listAllAdminTokens(api),
    revoke: (token_id: string) =>
      unwrap(api.DELETE('/auth/admin/tokens/{token_id}', { params: { path: { token_id } } })),
  }
}
