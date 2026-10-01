import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type {
  BroadShareConfirmation,
  DataAppDeployResult,
  DataAppDetail,
  DataAppLogs,
  DataAppPatchPayload,
  DataAppPatchResult,
  DataAppStopResult,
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
  }
}
