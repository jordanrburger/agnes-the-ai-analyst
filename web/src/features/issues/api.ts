import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { IssueQueueRow, IssueQueueStatus } from './types'

export function issuesApi(api: ApiClient) {
  return {
    // The legacy list caps at `limit=200` (js/issue_pages.js) — carried over
    // verbatim, not a new choice.
    list: (status: IssueQueueStatus): Promise<IssueQueueRow[]> =>
      unwrap(
        api.GET('/api/admin/issues', {
          params: { query: { status, limit: 200 } },
        }),
      ).then((envelope) => envelope.data),
  }
}
