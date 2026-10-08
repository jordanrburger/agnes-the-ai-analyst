import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type SecretsStatus = components['schemas']['DatasourceSecretsResponse']
export type SecretStatus = components['schemas']['DatasourceSecretStatus']
export type BigQueryConnection = components['schemas']['BigQueryTestConnectionResponse']

export const GWS_CLIENT_ID = 'AGNES_GWS_CLIENT_ID'
export const GWS_CLIENT_SECRET = 'AGNES_GWS_CLIENT_SECRET'
export const BQ_SERVICE_ACCOUNT = 'BIGQUERY_SERVICE_ACCOUNT_JSON'

export function datasourceCredentialsApi(api: ApiClient) {
  return {
    status: (): Promise<SecretsStatus> => unwrap(api.GET('/api/admin/datasource-secrets')),
    store: (name: string, value: string): Promise<unknown> =>
      unwrap(
        api.PUT('/api/admin/datasource-secrets/{name}', {
          params: { path: { name } },
          body: { value },
        }),
      ),
    clear: (name: string): Promise<unknown> =>
      unwrap(api.DELETE('/api/admin/datasource-secrets/{name}', { params: { path: { name } } })),
    validateGwsClientId: async (clientId: string): Promise<boolean> => {
      const result = await unwrap(
        api.POST('/api/admin/validate-gws-credentials', { body: { client_id: clientId } }),
      )
      return result.valid
    },
    testBigQuery: (): Promise<BigQueryConnection> =>
      unwrap(api.POST('/api/admin/bigquery/test-connection')),
  }
}

export type DatasourceCredentialsApi = ReturnType<typeof datasourceCredentialsApi>

export function connectionFailure(error: unknown): string {
  if (!(error instanceof ApiError)) return 'Request failed'
  const detail = error.detail
  if (detail && typeof detail === 'object') {
    const { message, hint, kind } = detail as Record<string, unknown>
    for (const value of [message, hint, kind]) if (typeof value === 'string' && value) return value
  }
  return error.message || 'connection failed'
}

export function saveFailure(error: unknown, invalid: Record<string, string>): string {
  if (!(error instanceof ApiError)) return 'Request failed'
  if (error.status === 409 && error.message.startsWith('vault_key_not_configured')) {
    return 'Vault key not configured — set AGNES_VAULT_KEY on the server before storing secrets.'
  }
  return invalid[error.message] ?? `Save failed: ${error.message || 'unknown error'}`
}
