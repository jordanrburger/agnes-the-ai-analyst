import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components, operations } from '../../api/schema'

export type TriageHealth = components['schemas']['TriageHealth']
export type TriageReportRef = components['schemas']['TriageReportRef']
export type TriageResponderLoad = components['schemas']['TriageResponderLoad']
export type ResponderHistory = components['schemas']['ResponderHistory']
export type ResponderHistoryMove = components['schemas']['ResponderHistoryMove']
export type ResponderHistorySummary = components['schemas']['ResponderHistorySummary']

const HISTORY_PAGE = 100

type HistoryParams = NonNullable<
  operations['get_history_api_admin_issue_triage_history_get']['parameters']['query']
>

export interface HistoryFilters {
  since: string
  until: string
  responder?: string
  move: NonNullable<HistoryParams['move']>
  q?: string
}

export function issueTriageApi(api: ApiClient) {
  return {
    health: (): Promise<TriageHealth> => unwrap(api.GET('/api/admin/issue-triage/health')),
    history: (filters: HistoryFilters, cursor: string | null): Promise<ResponderHistory> =>
      unwrap(
        api.GET('/api/admin/issue-triage/history', {
          params: {
            query: { ...filters, limit: HISTORY_PAGE, cursor: cursor ?? undefined },
          },
        }),
      ),
  }
}
