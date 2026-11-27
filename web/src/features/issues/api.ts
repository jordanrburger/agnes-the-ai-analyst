import type { ApiClient } from '../../api/client'
import { withSearch } from '../../patterns/listState'
import { unwrap } from '../../api/errors'
import type {
  IssueComment,
  IssueDetail,
  IssueDuplicateResult,
  IssueParticipantAdded,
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
    list: (status: IssueQueueStatus, q?: string): Promise<IssueQueuePage> =>
      unwrap(
        api.GET('/api/admin/issues', {
          params: { query: { status, limit: 200, ...withSearch(q) } },
        }),
      ).then(toPage),
    mine: (status: IssueQueueStatus, q?: string): Promise<IssueQueuePage> =>
      unwrap(
        api.GET('/api/issues/mine', {
          params: { query: { status, limit: 200, ...withSearch(q) } },
        }),
      ).then(toPage),
    assigned: (status: IssueQueueStatus, q?: string): Promise<IssueQueuePage> =>
      unwrap(
        api.GET('/api/issues/assigned', {
          params: { query: { status, limit: 200, ...withSearch(q) } },
        }),
      ).then(toPage),
    shared: (status: IssueQueueStatus, q?: string): Promise<IssueQueuePage> =>
      unwrap(
        api.GET('/api/issues/shared', {
          params: { query: { status, limit: 200, ...withSearch(q) } },
        }),
      ).then(toPage),
    addParticipant: (id: string, email: string): Promise<IssueParticipantAdded> =>
      unwrap(
        api.POST('/api/issues/{issue_id}/participants', {
          params: { path: { issue_id: id } },
          body: { email },
        }),
      ),
    removeParticipant: (id: string, participant: string): Promise<unknown> =>
      unwrap(
        api.DELETE('/api/issues/{issue_id}/participants/{participant}', {
          params: { path: { issue_id: id, participant } },
        }),
      ),
    people: async (
      id: string,
      term: string,
    ): Promise<{ id: string; email: string; name?: string | null }[]> =>
      (
        await unwrap(
          api.GET('/api/issues/{issue_id}/participant-search', {
            params: { path: { issue_id: id }, query: { q: term } },
          }),
        )
      ).data.map((person) => ({ id: person.user_id, email: person.email, name: person.name })),
    resolveAssigned: (id: string, note: string, version: number): Promise<IssueMutationResult> =>
      unwrap(
        api.POST('/api/issues/{issue_id}/resolve', {
          params: { path: { issue_id: id } },
          body: { resolution_note: note === '' ? null : note, version },
        }),
      ) as Promise<IssueMutationResult>,
    escalate: (id: string): Promise<{ report: IssueQueueRow }> =>
      unwrap(
        api.POST('/api/issues/{issue_id}/escalate', {
          params: { path: { issue_id: id } },
        }),
      ),
    awaitingReporterAssigned: (
      id: string,
      waiting: boolean,
      version: number,
    ): Promise<IssueMutationResult> =>
      unwrap(
        api.POST('/api/issues/{issue_id}/awaiting-reporter', {
          params: { path: { issue_id: id } },
          body: { waiting, version },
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
    markDuplicate: (
      id: string,
      of: string,
      reason: string,
      version: number,
    ): Promise<IssueDuplicateResult> =>
      unwrap(
        api.POST('/api/issues/{issue_id}/duplicate', {
          params: { path: { issue_id: id } },
          body: { of, reason, version },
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
    awaitingReporter: (id: string, waiting: boolean): Promise<IssueMutationResult> =>
      unwrap(
        api.POST('/api/admin/issues/{issue_id}/awaiting-reporter', {
          params: { path: { issue_id: id } },
          body: { waiting },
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
