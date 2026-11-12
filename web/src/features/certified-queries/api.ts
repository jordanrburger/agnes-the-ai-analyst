import type { ApiClient } from '../../api/client'
import { irreversible, unwrap } from '../../api/errors'
import type { CertifiedQueryDetail, CertifiedQueryList, CertifyPayload, QuerySearch } from './types'

const PAGE_SIZE = 100

export function certifiedQueriesApi(api: ApiClient) {
  const list = (
    search: QuerySearch,
    cursor: string | undefined,
    limit: number,
    metricId?: string,
  ): Promise<CertifiedQueryList> =>
    unwrap(
      api.GET('/api/certified-queries', {
        params: {
          query: {
            owner: search.owner,
            state: search.state,
            q: search.q,
            metric_id: metricId,
            cursor: cursor ?? null,
            limit,
          },
        },
      }),
    )
  return {
    page: (search: QuerySearch, cursor?: string) => list(search, cursor, PAGE_SIZE),
    forMetric: async (metricId: string) => {
      const rows: CertifiedQueryList['data'] = []
      let cursor: string | undefined
      for (;;) {
        const result = await list({}, cursor, 500, metricId)
        rows.push(...result.data)
        if (!result.has_more || !result.next_cursor) return rows
        cursor = result.next_cursor
      }
    },
    detail: (ref: string): Promise<CertifiedQueryDetail> =>
      unwrap(api.GET('/api/certified-queries/{query_id}', { params: { path: { query_id: ref } } })),
    certify: (id: string, payload: CertifyPayload): Promise<CertifiedQueryDetail> =>
      unwrap(
        api.PUT('/api/certified-queries/{query_id}/certification', {
          params: { path: { query_id: id } },
          body: {
            reference_params: payload.referenceParams,
            expected_result: payload.expectedResult,
            tolerance: payload.tolerance,
            expected_definition_hash: payload.expectedDefinitionHash,
          },
        }),
      ),
    revoke: (id: string, reason: string): Promise<CertifiedQueryDetail> =>
      irreversible(
        api.POST('/api/certified-queries/{query_id}/certification/revoke', {
          params: { path: { query_id: id } },
          body: { reason },
        }),
      ),
    setRefreshOnOpen: (id: string, refreshOnOpen: boolean): Promise<CertifiedQueryDetail> =>
      unwrap(
        api.PUT('/api/certified-queries/{query_id}/refresh-policy', {
          params: { path: { query_id: id } },
          body: { refresh_on_open: refreshOnOpen },
        }),
      ),
    assignOwner: (id: string, owner: string) =>
      unwrap(
        api.PUT('/api/admin/certified-query-owners/{query_id}', {
          params: { path: { query_id: id } },
          body: { owner },
        }),
      ),
    removeOwner: async (id: string): Promise<void> => {
      await unwrap(
        api.DELETE('/api/admin/certified-query-owners/{query_id}', {
          params: { path: { query_id: id } },
        }),
      )
    },
  }
}

export type CertifiedQueriesClient = ReturnType<typeof certifiedQueriesApi>
