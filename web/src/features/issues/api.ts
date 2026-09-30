import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { IssueQueueRow, IssueQueueStatus } from './types'

export interface IssueQueuePage {
  rows: IssueQueueRow[]
  categorizes?: boolean | null
}

export function issuesApi(api: ApiClient) {
  return {
    list: (status: IssueQueueStatus): Promise<IssueQueuePage> =>
      unwrap(
        api.GET('/api/admin/issues', {
          params: { query: { status, limit: 200 } },
        }),
      ).then((envelope) => ({ rows: envelope.data, categorizes: envelope.categorizes })),
  }
}
