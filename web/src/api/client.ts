import createClient from 'openapi-fetch'
import type { paths } from './schema'

// baseUrl is '' in the browser (same origin). Node's Request rejects relative
// URLs, so vitest passes 'http://localhost'.
export function createApiClient(
  csrfToken: string,
  baseUrl = '',
  headers: Record<string, string> = {},
) {
  return createClient<paths>({
    baseUrl,
    credentials: 'include',
    headers: { 'X-CSRF-Token': csrfToken, Accept: 'application/json', ...headers },
  })
}

export type ApiClient = ReturnType<typeof createApiClient>
