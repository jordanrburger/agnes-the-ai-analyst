import type { ApiClient } from '../../api/client'
import { ApiError, irreversible, unwrap } from '../../api/errors'
import type {
  ApprovalBlock,
  ApprovalPreview,
  CatalogSearch,
  Contract,
  ContractFields,
  MetricCatalog,
  MetricRow,
  MetricWaiting,
} from './types'

export type PolicyChange = {
  refresh_on_open?: boolean
  filterable_dimensions?: string[]
  reader_time_range?: boolean
}

export function metricsApi(api: ApiClient) {
  return {
    list: (search: CatalogSearch): Promise<MetricCatalog> =>
      unwrap(
        api.GET('/api/metrics', {
          params: {
            query: {
              view: 'summary',
              include: 'approval',
              q: search.q,
              domain: search.domain,
              source: search.source,
              model: search.model,
              no_model: search.no_model,
              owner: search.owner,
              state:
                search.approval && search.approval !== 'attention' ? search.approval : undefined,
              preset: search.approval === 'attention' ? 'attention' : undefined,
            },
          },
        }),
      ),
    waiting: async (metricId: string): Promise<MetricWaiting | null> => {
      try {
        return await unwrap(
          api.GET('/api/metric-catalog/{metric_id}/waiting', {
            params: { path: { metric_id: metricId } },
          }),
        )
      } catch (error) {
        if (error instanceof ApiError && (error.status === 404 || error.status === 501)) return null
        throw error
      }
    },
    resolveReport: (feedbackId: string, note: string | null) =>
      unwrap(
        api.POST('/api/semantic-feedback/{feedback_id}/resolution', {
          params: { path: { feedback_id: feedbackId } },
          body: { resolution_note: note },
        }),
      ),
    detail: (metricId: string): Promise<MetricRow> =>
      unwrap(api.GET('/api/metrics/{metric_id}', { params: { path: { metric_id: metricId } } })),
    preview: (metricId: string): Promise<ApprovalPreview> =>
      unwrap(
        api.GET('/api/metric-approvals/{metric_id}/preview', {
          params: { path: { metric_id: metricId }, query: {} },
        }),
      ),
    previewDraft: (metricId: string, draft: ContractFields): Promise<ApprovalPreview> =>
      unwrap(
        api.POST('/api/metric-approvals/{metric_id}/preview', {
          params: { path: { metric_id: metricId } },
          body: {
            time_column: draft.time_column,
            required_predicates: draft.required_predicates,
            dimensions: draft.dimensions,
            grains: draft.grains,
            ...(draft.time_column_cast ? { time_column_cast: draft.time_column_cast } : {}),
          },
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
      irreversible(
        api.POST('/api/metric-approvals/{metric_id}/revoke', {
          params: { path: { metric_id: metricId } },
          body: { reason },
        }),
      ),
    setPolicy: (metricId: string, change: PolicyChange): Promise<ApprovalBlock> =>
      unwrap(
        api.PUT('/api/metric-approvals/{metric_id}/policy', {
          params: { path: { metric_id: metricId } },
          body: change,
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
