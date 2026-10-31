import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type {
  IssueComment,
  IssueDetail,
  IssueQueueRow,
  IssueQueueStatus,
  IssueReassignResult,
} from './types'

export const LIST_REFRESH_MS = 30_000

export const DETAIL_REFRESH_MS = 10_000

export interface MirrorGap {
  name: string
  why: string
}

export interface IssueQueuePage {
  rows: IssueQueueRow[]
  categorizes?: boolean | null
  mirrorGap: MirrorGap[]
  responderQueue: boolean
}

export interface IssueMutationResult {
  number?: number
  cleared_external_key?: string | null
}

function toPage(envelope: {
  data: IssueQueueRow[]
  categorizes?: boolean | null
  mirror_gap?: MirrorGap[] | null
  responder_queue?: boolean | null
}): IssueQueuePage {
  return {
    rows: envelope.data,
    categorizes: envelope.categorizes,
    mirrorGap: envelope.mirror_gap ?? [],
    responderQueue: envelope.responder_queue === true,
  }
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
    assigned: (status: IssueQueueStatus): Promise<IssueQueuePage> =>
      unwrap(
        api.GET('/api/issues/assigned', {
          params: { query: { status, limit: 200 } },
        }),
      ).then(toPage),
    resolveAssigned: (id: string, note: string, version: number): Promise<IssueMutationResult> =>
      unwrap(
        api.POST('/api/issues/{issue_id}/resolve', {
          params: { path: { issue_id: id } },
          body: { resolution_note: note === '' ? null : note, version },
        }),
      ) as Promise<IssueMutationResult>,
    reassign: (
      id: string,
      to: string,
      reason: string,
      version: number,
    ): Promise<IssueReassignResult> =>
      unwrap(
        api.POST('/api/issues/{issue_id}/reassign', {
          params: { path: { issue_id: id } },
          body: { to, reason, version },
        }),
      ),
    detail: (id: string): Promise<IssueDetail> =>
      unwrap(api.GET('/api/issues/{issue_id}', { params: { path: { issue_id: id } } })),
    resolve: (id: string, note: string): Promise<IssueMutationResult> =>
      unwrap(
        api.POST('/api/admin/issues/{issue_id}/resolve', {
          params: { path: { issue_id: id } },
          body: { resolution_note: note === '' ? null : note },
        }),
      ) as Promise<IssueMutationResult>,
    unlinkExternal: (id: string, reason: string): Promise<IssueMutationResult> =>
      unwrap(
        api.POST('/api/admin/issues/{issue_id}/unlink-external', {
          params: { path: { issue_id: id } },
          body: { reason },
        }),
      ) as Promise<IssueMutationResult>,
    comment: (id: string, body: string, attachmentCount = 0): Promise<IssueComment> =>
      unwrap(
        api.POST('/api/issues/{issue_id}/comments', {
          params: { path: { issue_id: id } },
          body: { body, attachment_count: attachmentCount },
        }),
      ),
  }
}
