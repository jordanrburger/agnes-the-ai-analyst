import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { IssueQueueRow, IssueQueueStatus } from './types'

export interface IssueQueuePage {
  rows: IssueQueueRow[]
  /** The server's instance-wide answer to "does the Category column apply";
      absent from a server older than this field. */
  categorizes?: boolean | null
}

export function issuesApi(api: ApiClient) {
  return {
    // The legacy list caps at `limit=200` (js/issue_pages.js) — carried over
    // verbatim, not a new choice.
    list: (status: IssueQueueStatus): Promise<IssueQueuePage> =>
      unwrap(
        api.GET('/api/admin/issues', {
          params: { query: { status, limit: 200 } },
        }),
      ).then((envelope) => ({ rows: envelope.data, categorizes: envelope.categorizes })),
  }
}
