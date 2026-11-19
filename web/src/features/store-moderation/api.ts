import type { ApiClient } from '../../api/client'
import { withSearch } from '../../patterns/listState'
import { unwrap } from '../../api/errors'
import type {
  ShareRequestDecision,
  ShareRequestItem,
  ShareRequestsPage,
  VerificationRequestsPage,
} from './types'

const SUBMISSION_NEEDS_REVIEW_STATUS = 'blocked_inline,blocked_llm,review_error'

export function storeModerationApi(api: ApiClient) {
  return {
    pendingSubmissionsTotal: (): Promise<number> =>
      unwrap(
        api.GET('/api/admin/store/submissions', {
          params: { query: { status: SUBMISSION_NEEDS_REVIEW_STATUS, limit: 1 } },
        }),
      ).then((page) => page.total),
    pendingShareRequests: (q?: string): Promise<ShareRequestsPage> =>
      unwrap(
        api.GET('/api/admin/share-requests', {
          params: { query: { status: 'pending', limit: 200, ...withSearch(q) } },
        }),
      ),
    decideShareRequest: (id: string, decision: ShareRequestDecision): Promise<ShareRequestItem> =>
      unwrap(
        api.PATCH('/api/admin/share-requests/{request_id}', {
          params: { path: { request_id: id } },
          body: { decision },
        }),
      ),
    verificationRequests: (q?: string): Promise<VerificationRequestsPage> =>
      unwrap(
        api.GET('/api/admin/store/verification-requests', {
          params: { query: { limit: 200, ...withSearch(q) } },
        }),
      ),
  }
}
