import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type {
  BroadShareConfirmation,
  DataAppDeployment,
  DataAppDeploymentsList,
  DataAppDeployResult,
  DataAppDetail,
  DataAppLogs,
  DataAppPatchPayload,
  DataAppPatchResult,
  DataAppReadiness,
  DataAppSecretsList,
  DataAppSecretSetResult,
  DataAppSecretUnsetResult,
  DataAppStopResult,
  DataAppTable,
} from './types'

export function asBroadShareConfirmation(error: unknown): BroadShareConfirmation | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null
  try {
    const detail = JSON.parse(error.message) as { error?: string; hint?: string }
    if (
      detail.error === 'broad_share_needs_confirmation' ||
      detail.error === 'recipient_missing_package_grant'
    ) {
      return {
        error: detail.error,
        hint: detail.hint ?? 'Resend with confirmation to proceed anyway.',
      }
    }
  } catch {
    return null
  }
  return null
}

export function dataAppDetailApi(api: ApiClient) {
  return {
    get: (slug: string): Promise<DataAppDetail> =>
      unwrap(api.GET('/api/data-apps/{slug}', { params: { path: { slug } } })),
    patch: (slug: string, payload: DataAppPatchPayload): Promise<DataAppPatchResult> =>
      unwrap(
        api.PATCH('/api/data-apps/{slug}', {
          params: { path: { slug } },
          body: payload,
        }),
      ),
    deploy: (slug: string, isDraft: boolean): Promise<DataAppDeployResult> =>
      unwrap(
        api.POST('/api/data-apps/{slug}/deploy', {
          params: { path: { slug } },
          body: isDraft ? { mode: 'dev' } : {},
        }),
      ),
    stop: (slug: string): Promise<DataAppStopResult> =>
      unwrap(api.POST('/api/data-apps/{slug}/stop', { params: { path: { slug } } })),
    logs: (slug: string, tail = 200): Promise<DataAppLogs> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/logs', {
          params: { path: { slug }, query: { tail } },
        }),
      ),
    remove: (slug: string): Promise<void> =>
      unwrap(api.DELETE('/api/data-apps/{slug}', { params: { path: { slug } } })),
    readiness: (slug: string): Promise<DataAppReadiness> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/readiness', {
          params: { path: { slug } },
        }) as unknown as Promise<{ data?: DataAppReadiness; error?: unknown; response: Response }>,
      ),
    secrets: (slug: string): Promise<DataAppSecretsList> =>
      unwrap(api.GET('/api/data-apps/{slug}/secrets', { params: { path: { slug } } })),
    setSecret: (slug: string, name: string, value: string): Promise<DataAppSecretSetResult> =>
      unwrap(
        api.PUT('/api/data-apps/{slug}/secrets/{name}', {
          params: { path: { slug, name } },
          body: { value },
        }),
      ),
    unsetSecret: (slug: string, name: string): Promise<DataAppSecretUnsetResult> =>
      unwrap(
        api.DELETE('/api/data-apps/{slug}/secrets/{name}', {
          params: { path: { slug, name } },
        }),
      ),
    deployments: (slug: string): Promise<DataAppDeploymentsList> =>
      unwrap(api.GET('/api/data-apps/{slug}/deployments', { params: { path: { slug } } })),
    rollback: (slug: string, deploymentId: string): Promise<DataAppDeployResult> =>
      unwrap(
        api.POST('/api/data-apps/{slug}/deployments/{deployment_id}/rollback', {
          params: { path: { slug, deployment_id: deploymentId } },
        }),
      ),
    tables: (slug: string): Promise<{ tables: DataAppTable[] }> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/tables', {
          params: { path: { slug } },
        }) as unknown as Promise<{
          data?: { tables: DataAppTable[] }
          error?: unknown
          response: Response
        }>,
      ),
  }
}

export type { DataAppDeployment }
