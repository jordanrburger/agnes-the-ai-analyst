import createClient from 'openapi-fetch'
import type { paths } from './schema'
import { sessionExpiry } from './sessionExpiry'

// baseUrl is '' in the browser (same origin). Node's Request rejects relative
// URLs, so vitest passes 'http://localhost'.
export function createApiClient(
  csrfToken: string,
  baseUrl = '',
  headers: Record<string, string> = {},
) {
  const client = createClient<paths>({
    baseUrl,
    credentials: 'include',
    headers: { 'X-CSRF-Token': csrfToken, Accept: 'application/json', ...headers },
  })
  client.use(sessionExpiry)
  return client
}

export type ApiClient = ReturnType<typeof createApiClient>
