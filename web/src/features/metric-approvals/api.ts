import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type {
  ApprovalBlock,
  ApprovalPreview,
  Contract,
  MetricApprovalRow,
  OwnerFacet,
  StateFacet,
} from './types'

export function metricApprovalsApi(api: ApiClient) {
  return {
    list: (owner: OwnerFacet, state: StateFacet): Promise<MetricApprovalRow[]> =>
      unwrap(api.GET('/api/metric-approvals', { params: { query: { owner, state } } })).then(
        (page) => page.metrics,
      ),
    one: (metricId: string): Promise<MetricApprovalRow | null> =>
      unwrap(
        api.GET('/api/metric-approvals', {
          params: { query: { owner: 'all', metric_id: metricId } },
        }),
      ).then((page) => page.metrics[0] ?? null),
    preview: (metricId: string): Promise<ApprovalPreview> =>
      unwrap(
        api.GET('/api/metric-approvals/{metric_id}/preview', {
          params: { path: { metric_id: metricId } },
        }),
      ),
    approve: (
      metricId: string,
      contract: Contract,
      maxAgeS: number,
      expectedDefinitionHash: string,
    ): Promise<ApprovalBlock> =>
      unwrap(
        api.PUT('/api/metric-approvals/{metric_id}', {
          params: { path: { metric_id: metricId } },
          body: {
            contract,
            max_age_s: maxAgeS,
            expected_definition_hash: expectedDefinitionHash,
          },
        }),
      ),
    revoke: (metricId: string, reason: string): Promise<ApprovalBlock> =>
      unwrap(
        api.POST('/api/metric-approvals/{metric_id}/revoke', {
          params: { path: { metric_id: metricId } },
          body: { reason },
        }),
      ),
    assignOwner: (metricId: string, owner: string) =>
      unwrap(
        api.PUT('/api/admin/metric-owners/{metric_id}', {
          params: { path: { metric_id: metricId } },
          body: { owner },
        }),
      ),
    removeOwner: async (metricId: string): Promise<void> => {
      await unwrap(
        api.DELETE('/api/admin/metric-owners/{metric_id}', {
          params: { path: { metric_id: metricId } },
        }),
      )
    },
  }
}
