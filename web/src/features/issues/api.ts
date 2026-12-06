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

const ISSUES_PAGE_SIZE = 200

export interface IssueQueuePage {
  rows: IssueQueueRow[]
  total: number
  nextOffset?: number
  categorizes?: boolean | null
  mirrorGap: MirrorGap[]
  responderQueue: boolean
}

export interface IssueMutationResult {
  number?: number
  cleared_external_key?: string | null
}

interface QueueEnvelope {
  data: IssueQueueRow[]
  truncated?: { total: number } | null
  categorizes?: boolean | null
  mirror_gap?: MirrorGap[] | null
  responder_queue?: boolean | null
}

const toPage =
  (offset: number) =>
  (envelope: QueueEnvelope): IssueQueuePage => {
    const loaded = offset + envelope.data.length
    const total = envelope.data.length > 0 ? envelope.truncated?.total : undefined
    return {
      rows: envelope.data,
      total: total ?? loaded,
      nextOffset: total === undefined ? undefined : loaded,
      categorizes: envelope.categorizes,
      mirrorGap: envelope.mirror_gap ?? [],
      responderQueue: envelope.responder_queue === true,
    }
  }

const queueQuery = (status: IssueQueueStatus, q: string | undefined, offset: number) => ({
  params: {
    query: {
      status,
      limit: ISSUES_PAGE_SIZE,
      ...(offset > 0 ? { offset } : {}),
      ...withSearch(q),
    },
  },
})

export type IssuesClient = ReturnType<typeof issuesApi>

export type IssueQueueLoader = (
  status: IssueQueueStatus,
  q?: string,
  offset?: number,
) => Promise<IssueQueuePage>

export function issuesApi(api: ApiClient) {
  return {
    list: (status: IssueQueueStatus, q?: string, offset = 0): Promise<IssueQueuePage> =>
      unwrap(api.GET('/api/admin/issues', queueQuery(status, q, offset))).then(toPage(offset)),
    mine: (status: IssueQueueStatus, q?: string, offset = 0): Promise<IssueQueuePage> =>
      unwrap(api.GET('/api/issues/mine', queueQuery(status, q, offset))).then(toPage(offset)),
    assigned: (status: IssueQueueStatus, q?: string, offset = 0): Promise<IssueQueuePage> =>
      unwrap(api.GET('/api/issues/assigned', queueQuery(status, q, offset))).then(toPage(offset)),
    shared: (status: IssueQueueStatus, q?: string, offset = 0): Promise<IssueQueuePage> =>
      unwrap(api.GET('/api/issues/shared', queueQuery(status, q, offset))).then(toPage(offset)),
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
