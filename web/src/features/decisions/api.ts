import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { DecisionDomain } from './form'
import type {
  Decision,
  DecisionInput,
  DecisionList,
  DecisionPerson,
  DecisionStatusFilter,
} from './types'

export const DECISIONS_PAGE_SIZE = 50
const FILTER_MAX_CHARS = 200

function clampFilter(q: string | undefined): string | undefined {
  return q ? Array.from(q).slice(0, FILTER_MAX_CHARS).join('') : undefined
}

export interface DecisionListParams {
  status: DecisionStatusFilter
  q?: string
  domainId?: string
  offset?: number
}

export function decisionsApi(api: ApiClient) {
  const list = (params: DecisionListParams): Promise<DecisionList> =>
    unwrap(
      api.GET('/api/decisions', {
        params: {
          query: {
            status: params.status,
            q: clampFilter(params.q),
            domain_id: params.domainId || undefined,
            offset: params.offset ?? 0,
            limit: DECISIONS_PAGE_SIZE,
          },
        },
      }),
    )
  return {
    list,
    listAll: async (params: Omit<DecisionListParams, 'offset'>): Promise<Decision[]> => {
      const found: Decision[] = []
      let offset = 0
      for (;;) {
        const page = await list({ ...params, offset })
        const seen = new Set(found.map((d) => d.id))
        const fresh = page.items.filter((d) => !seen.has(d.id))
        found.push(...fresh)
        if (!page.has_more || fresh.length === 0) return found
        offset += page.items.length
      }
    },
    people: async (q: string, domainId?: string): Promise<DecisionPerson[]> =>
      (
        await unwrap(
          api.GET('/api/decisions/people', { params: { query: { q, domain_id: domainId } } }),
        )
      ).people,
    decisionDomains: async (): Promise<DecisionDomain[] | null> =>
      (await unwrap(api.GET('/api/decisions', { params: { query: { limit: 1 } } })))
        .decision_domains,
    detail: (id: string): Promise<Decision> =>
      unwrap(api.GET('/api/decisions/{decision_id}', { params: { path: { decision_id: id } } })),
    record: (body: DecisionInput): Promise<Decision> =>
      unwrap(api.POST('/api/decisions', { body })),
    supersede: (id: string, body: DecisionInput): Promise<Decision> =>
      unwrap(
        api.POST('/api/decisions/{decision_id}/supersession', {
          params: { path: { decision_id: id } },
          body,
        }),
      ),
    confirm: (id: string, init: { keepalive?: boolean } = {}): Promise<Decision> =>
      unwrap(
        api.POST('/api/decisions/{decision_id}/confirmation', {
          params: { path: { decision_id: id } },
          ...init,
        }),
      ),
    reject: (id: string, note: string): Promise<Decision> =>
      unwrap(
        api.POST('/api/decisions/{decision_id}/rejection', {
          params: { path: { decision_id: id } },
          body: { note },
        }),
      ),
    retire: (id: string, reason: string): Promise<Decision> =>
      unwrap(
        api.POST('/api/decisions/{decision_id}/retirement', {
          params: { path: { decision_id: id } },
          body: { reason },
        }),
      ),
    reaffirm: (id: string, reviewBy: string | null): Promise<Decision> =>
      unwrap(
        api.POST('/api/decisions/{decision_id}/reaffirmation', {
          params: { path: { decision_id: id } },
          body: { review_by: reviewBy },
        }),
      ),
  }
}

export type DecisionsClient = ReturnType<typeof decisionsApi>
