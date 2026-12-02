import type { ApiClient } from '../../api/client'
import { irreversible, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type DataApproval = components['schemas']['ArtifactDataApprovalOut']
export type DataApprovalState = DataApproval['state']

export const DATA_APPROVALS_KEY = ['admin-artifact-data-approvals'] as const

export function dataApprovalsApi(api: ApiClient) {
  return {
    list: (params: {
      q?: string
      state?: DataApprovalState
      artifactId?: string
      cursor?: string | null
    }) =>
      unwrap(
        api.GET('/api/admin/artifact-data-approvals', {
          params: {
            query: {
              ...(params.q ? { q: params.q } : {}),
              ...(params.state ? { state: params.state } : {}),
              ...(params.artifactId ? { artifact_id: params.artifactId } : {}),
              ...(params.cursor ? { cursor: params.cursor } : {}),
            },
          },
        }),
      ),
    revoke: (id: string, reason: string) =>
      irreversible(
        api.POST('/api/admin/artifact-data-approvals/{approval_id}/revoke', {
          params: { path: { approval_id: id } },
          body: { reason: reason || null },
        }),
      ),
  }
}
