import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { DECISIONS_PATH } from './types'

export type DecisionRequest = components['schemas']['DecisionRequestOut']
export type DecisionRequestList = components['schemas']['DecisionRequestListOut']
export type DecisionRequestInput = components['schemas']['DecisionRequestIn']
export type DecisionRequestFiled = components['schemas']['DecisionRequestFiledOut']
export type DecisionRequestDecideInput = components['schemas']['DecisionRequestDecideIn']
export type DecisionRequestDecided = components['schemas']['DecisionRequestDecidedOut']

export type RequestScope = 'mine' | 'routed' | 'all'
export type RequestStatusFilter = 'draft' | 'open' | 'decided' | 'declined' | 'withdrawn' | 'all'

export const REQUESTS_PAGE_SIZE = 50
export const REQUESTS_PATH = `${DECISIONS_PATH}/requests`

export function requestPath(id: string): string {
  return `${REQUESTS_PATH}/${encodeURIComponent(id)}`
}

export function decideRequestPath(id: string): string {
  return `${requestPath(id)}/decide`
}

export function newRequestPath(openQuestionId?: string): string {
  const path = `${REQUESTS_PATH}/new`
  return openQuestionId ? `${path}?open_question=${encodeURIComponent(openQuestionId)}` : path
}

export interface RequestListParams {
  scope: RequestScope
  status: RequestStatusFilter
  q?: string
  offset?: number
}

export function decisionRequestsApi(api: ApiClient) {
  const path = (id: string) => ({ params: { path: { request_id: id } } })
  return {
    list: (params: RequestListParams): Promise<DecisionRequestList> =>
      unwrap(
        api.GET('/api/decision-requests', {
          params: {
            query: {
              scope: params.scope,
              status: params.status,
              q: params.q ? Array.from(params.q).slice(0, 200).join('') : undefined,
              offset: params.offset ?? 0,
              limit: REQUESTS_PAGE_SIZE,
            },
          },
        }),
      ),
    detail: (id: string): Promise<DecisionRequest> =>
      unwrap(api.GET('/api/decision-requests/{request_id}', path(id))),
    file: (body: DecisionRequestInput): Promise<DecisionRequestFiled> =>
      unwrap(api.POST('/api/decision-requests', { body })),
    confirm: (id: string): Promise<DecisionRequestFiled> =>
      unwrap(api.POST('/api/decision-requests/{request_id}/confirmation', path(id))),
    discard: async (id: string): Promise<void> => {
      await unwrap(api.DELETE('/api/decision-requests/{request_id}', path(id)))
    },
    vote: (id: string): Promise<DecisionRequest> =>
      unwrap(api.POST('/api/decision-requests/{request_id}/votes', path(id))),
    decide: (id: string, body: DecisionRequestDecideInput): Promise<DecisionRequestDecided> =>
      unwrap(api.POST('/api/decision-requests/{request_id}/decision', { ...path(id), body })),
    decline: (id: string, note: string): Promise<DecisionRequest> =>
      unwrap(
        api.POST('/api/decision-requests/{request_id}/declination', {
          ...path(id),
          body: { note },
        }),
      ),
    withdraw: (id: string, note: string): Promise<DecisionRequest> =>
      unwrap(
        api.POST('/api/decision-requests/{request_id}/withdrawal', { ...path(id), body: { note } }),
      ),
  }
}

export type DecisionRequestsClient = ReturnType<typeof decisionRequestsApi>

const STATUS_LABELS: Record<string, string> = {
  draft: 'Draft',
  open: 'Open',
  decided: 'Decided',
  declined: 'Declined',
  withdrawn: 'Withdrawn',
}

export type RequestTone = 'green' | 'amber-inverse' | 'gray-inverse' | 'blue-inverse'

export function requestStatusBadge(row: Pick<DecisionRequest, 'status' | 'pending_decision_id'>): {
  label: string
  color: RequestTone
} {
  if (row.status === 'open' && row.pending_decision_id) {
    return { label: 'Waiting for its decider', color: 'amber-inverse' }
  }
  const label = STATUS_LABELS[row.status] ?? row.status
  if (row.status === 'decided') return { label, color: 'green' }
  if (row.status === 'open') return { label, color: 'blue-inverse' }
  if (row.status === 'draft') return { label, color: 'amber-inverse' }
  return { label, color: 'gray-inverse' }
}

const ERROR_TEXT: Record<string, string> = {
  memory_conflict_choice_required: 'Choose what corporate memory keeps.',
  memory_conflict_statement_too_long:
    'The chosen statement is longer than a decision allows. Decide the change in memory review instead.',
  memory_conflict_not_organisation_wide:
    'This knowledge is kept for a group, not the whole organisation, so it is decided in memory review.',
  memory_conflict_statement_empty:
    'The chosen statement is empty, so it cannot become a decision. Choose the other statement or decide the change in memory review.',
  memory_conflict_statement_mismatch:
    'For a conflict in corporate memory, the decision states the chosen statement. Leave the statement out.',
  memory_conflict_needs_new_decision:
    'A conflict in corporate memory is answered with a new decision, not by linking one.',
  memory_conflict_decided_by_self:
    'Decide this request yourself: a conflict in corporate memory cannot be recorded for someone else.',
  memory_conflict_proposal_not_open:
    'The change to corporate memory was already decided elsewhere. Reload the request.',
  memory_conflict_target_not_active:
    'The memory item is no longer active, so the change cannot be applied. Reload the request.',
  memory_conflict_not_a_curator:
    'The change touches a memory domain you do not decide for, so an admin has to decide it.',
  request_not_found: 'This request does not exist or you cannot see it.',
  not_open: 'This request is no longer open.',
  not_a_draft: 'This request is not a draft any more.',
  not_the_requester: 'Only the person who asked can do that.',
  decision_rights_required:
    'You do not hold decision rights for this request’s domain (requests without one need an admin).',
  decision_pending: 'A decision for this request is waiting for its decider to confirm it.',
  decision_not_found: 'That decision does not exist or you cannot see it.',
  decision_not_active: 'That decision is no longer binding, so it cannot answer the request.',
  admin_required: 'Only an admin can do that.',
  unknown_domain: 'That domain no longer exists. Pick another one.',
  rate_limited: 'You have asked for several decisions in the last minute. Try again shortly.',
  empty_question: 'Write the question you need decided.',
  question_not_found: 'That open question no longer exists.',
  unknown_decider: 'No active person has that user id.',
  decider_lacks_decision_rights:
    'The person you named does not hold decision rights for this request’s domain.',
}

export function requestErrorText(error: unknown): string {
  const detail = (error as { detail?: unknown } | null)?.detail
  const code =
    detail && typeof detail === 'object' && 'code' in detail ? String(detail.code) : undefined
  return (code && ERROR_TEXT[code]) || 'Could not complete that action.'
}
