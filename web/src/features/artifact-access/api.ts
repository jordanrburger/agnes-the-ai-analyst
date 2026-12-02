import type { ApiClient } from '../../api/client'
import { ApiError, errorCode, unwrap } from '../../api/errors'

export const KEYS = {
  mine: (share: string) => ['artifact-access', 'mine', share] as const,
}

export const ACCESS_REQUEST_CLOSED = 'This access request is already closed.'

export async function decideArtifactAccess(
  api: ApiClient,
  requestId: string,
  decision: 'approve' | 'decline',
  options: { level?: string; keepalive?: boolean } = {},
) {
  try {
    return await unwrap(
      api.POST('/api/artifacts/access-requests/{request_id}/decision', {
        params: { path: { request_id: requestId } },
        body:
          decision === 'approve' && options.level
            ? { decision, level: options.level }
            : { decision },
        ...(options.keepalive ? { keepalive: true } : {}),
      }),
    )
  } catch (error) {
    if (
      error instanceof ApiError &&
      error.status === 409 &&
      errorCode(error.detail) === 'request_closed'
    )
      return null
    throw error
  }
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
