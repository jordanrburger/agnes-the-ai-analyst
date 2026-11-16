import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { OwnedBy, ReassignResponse } from './types'

const OWNERS_PAGE = 100
const ARTIFACTS_PAGE = 200
const PEOPLE_PAGE = 20

export function handoverApi(api: ApiClient) {
  return {
    owners: (after: string | null) =>
      unwrap(
        api.GET('/api/admin/artifacts/deactivated-owners', {
          params: { query: { limit: OWNERS_PAGE, ...(after ? { cursor: after } : {}) } },
        }),
      ),
    ownedBy: (userId: string, after: string | null, limit = ARTIFACTS_PAGE): Promise<OwnedBy> =>
      unwrap(
        api.GET('/api/admin/artifacts/owned-by/{user_id}', {
          params: {
            path: { user_id: userId },
            query: { limit, ...(after ? { cursor: after } : {}) },
          },
        }),
      ),
    reassign: (body: {
      from_user_id: string
      new_owner_user_id: string
      artifact_ids?: string[]
      after?: string
    }): Promise<ReassignResponse> => unwrap(api.POST('/api/admin/artifacts/reassign', { body })),
    people: (search: string) =>
      unwrap(api.GET('/api/users', { params: { query: { search, limit: PEOPLE_PAGE } } })),
  }
}

export type HandoverApi = ReturnType<typeof handoverApi>
