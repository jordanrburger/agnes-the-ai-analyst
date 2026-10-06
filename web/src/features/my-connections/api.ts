import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'

export type MyConnections = components['schemas']['MyConnectionsResponse']
export type ConnectionSource = components['schemas']['MyConnectionSource']
export type ConnectBanner = components['schemas']['MyConnectBanner']
export type SourceCredential = components['schemas']['MySourceCredential']
export type ConnectParams = { connected?: string; connect_error?: string; retry?: string }

export type TestOutcome = { ok: boolean; message: string }

function detailOf(error: unknown): string {
  if (!error || typeof error !== 'object') return ''
  const { detail, message } = error as { detail?: unknown; message?: unknown }
  if (typeof detail === 'string' && detail) return detail
  if (typeof message === 'string' && message) return message
  return ''
}

export function myConnectionsApi(api: ApiClient) {
  const source = (id: string) => ({ params: { path: { source_id: id } } })
  return {
    list: (query: ConnectParams): Promise<MyConnections> =>
      unwrap(api.GET('/api/me/connections', { params: { query } })),
    saveSecret: async (id: string, value: string): Promise<number> =>
      (await api.PUT('/api/mcp/sources/{source_id}/my-secret', { ...source(id), body: { value } }))
        .response.status,
    removeSecret: async (id: string): Promise<number> =>
      (await api.DELETE('/api/mcp/sources/{source_id}/my-secret', source(id))).response.status,
    disconnectSourceCredential: async (connection: string): Promise<number> =>
      (
        await api.DELETE('/api/source-credentials/{connection}', {
          params: { path: { connection } },
        })
      ).response.status,
    disconnect: async (id: string): Promise<number> =>
      (await api.DELETE('/api/mcp/sources/{source_id}/oauth/connection', source(id))).response
        .status,
    testSecret: async (id: string): Promise<TestOutcome> => {
      const { data, error, response } = await api.POST(
        '/api/mcp/sources/{source_id}/my-secret/test',
        source(id),
      )
      if (response.ok && data?.ok)
        return { ok: true, message: `Works — ${data.tool_count ?? '?'} tools reachable.` }
      return {
        ok: false,
        message: detailOf(error) || detailOf(data) || `Test failed (${response.status}).`,
      }
    },
  }
}

export type MyConnectionsApi = ReturnType<typeof myConnectionsApi>
