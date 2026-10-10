import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type {
  StoreSubmissionActionStatusResponse,
  StoreSubmissionDetailResponse,
  StoreSubmissionOverrideResponse,
} from './types'

export function submissionDetailApi(api: ApiClient) {
  return {
    get: (submission_id: string): Promise<StoreSubmissionDetailResponse> =>
      unwrap(
        api.GET('/api/admin/store/submissions/{submission_id}/detail', {
          params: { path: { submission_id } },
        }),
      ),
    override: (submission_id: string, reason: string): Promise<StoreSubmissionOverrideResponse> =>
      unwrap(
        api.POST('/api/admin/store/submissions/{submission_id}/override', {
          params: { path: { submission_id } },
          body: { reason },
        }),
      ),
    rescan: (submission_id: string): Promise<StoreSubmissionActionStatusResponse> =>
      unwrap(
        api.POST('/api/admin/store/submissions/{submission_id}/rescan', {
          params: { path: { submission_id } },
        }),
      ),
    retry: (submission_id: string): Promise<StoreSubmissionActionStatusResponse> =>
      unwrap(
        api.POST('/api/admin/store/submissions/{submission_id}/retry', {
          params: { path: { submission_id } },
        }),
      ),
    remove: (submission_id: string): Promise<void> =>
      unwrap(
        api.DELETE('/api/admin/store/submissions/{submission_id}', {
          params: { path: { submission_id } },
        }),
      ),
  }
}
