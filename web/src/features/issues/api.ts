import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { IssueComment, IssueDetail, IssueQueueRow, IssueQueueStatus } from './types'

export interface IssueQueuePage {
  rows: IssueQueueRow[]
  categorizes?: boolean | null
}

function toPage(envelope: { data: IssueQueueRow[]; categorizes?: boolean | null }): IssueQueuePage {
  return { rows: envelope.data, categorizes: envelope.categorizes }
}

export function issuesApi(api: ApiClient) {
  return {
    list: (status: IssueQueueStatus): Promise<IssueQueuePage> =>
      unwrap(
        api.GET('/api/admin/issues', {
          params: { query: { status, limit: 200 } },
        }),
      ).then(toPage),
    mine: (status: IssueQueueStatus): Promise<IssueQueuePage> =>
      unwrap(
        api.GET('/api/issues/mine', {
          params: { query: { status, limit: 200 } },
        }),
      ).then(toPage),
    detail: (id: string): Promise<IssueDetail> =>
      unwrap(api.GET('/api/issues/{issue_id}', { params: { path: { issue_id: id } } })),
    comment: (id: string, body: string): Promise<IssueComment> =>
      unwrap(
        api.POST('/api/issues/{issue_id}/comments', {
          params: { path: { issue_id: id } },
          body: { body, attachment_count: 0 },
        }),
      ),
  }
}
