import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'
import { refreshRail } from './railRefresh'
import type {
  Check,
  CheckDetail,
  CheckListParams,
  Decision,
  DecisionBody,
  Domain,
  Item,
  ItemDetail,
  ItemListParams,
  ItemPage,
  Impact,
  Improvements,
  OpenQuestion,
  OpenQuestionDetail,
  QuestionDraft,
  QuestionResolution,
  QuestionResolutionBody,
  SourceGap,
  SourceGapPage,
  SourceGapStatus,
  Pipeline,
  TopicFinding,
  TopicFindings,
  Proposal,
  ProposalListParams,
  ProposalPage,
  PromoteBody,
  ProposalSummary,
  MergeBody,
  MergeResult,
  RetargetBody,
  StatementEdit,
  StatementEditBody,
  ShareTarget,
  ReachPreview,
  UsageResponse,
} from './types'

export type DataRequest = components['schemas']['DataRequest']
export type DataRequestDetail = components['schemas']['DataRequestDetail']
export type DataRequestReport = components['schemas']['DataRequestReport']
export type SourceHint = components['schemas']['SourceHint']
export type DataRequestResolution = components['schemas']['DataRequestResolutionBody']
export type DataRequestPage = components['schemas']['DataRequestList']

export interface DataRequestListParams {
  state?: 'open' | 'closed' | 'all'
  q?: string
  limit?: number
  offset?: number
}

export function improvementApi(api: ApiClient) {
  return {
    refreshRail: (): Promise<void> => refreshRail(api),
    proposalPage: (params: ProposalListParams = {}): Promise<ProposalPage> =>
      unwrap(api.GET('/api/memory/proposals', { params: { query: { limit: 200, ...params } } })),
    proposals: async (params: ProposalListParams = {}): Promise<ProposalSummary[]> =>
      (
        await unwrap(
          api.GET('/api/memory/proposals', { params: { query: { limit: 200, ...params } } }),
        )
      ).proposals,
    proposal: (id: string): Promise<Proposal> =>
      unwrap(
        api.GET('/api/memory/proposals/{proposal_id}', { params: { path: { proposal_id: id } } }),
      ),
    decide: (id: string, body: DecisionBody): Promise<Decision> =>
      unwrap(
        api.PATCH('/api/memory/proposals/{proposal_id}', {
          params: { path: { proposal_id: id } },
          body,
        }),
      ),
    editStatement: (id: string, body: StatementEditBody): Promise<StatementEdit> =>
      unwrap(
        api.PUT('/api/memory/proposals/{proposal_id}/statement', {
          params: { path: { proposal_id: id } },
          body,
        }),
      ),
    requeueChecks: (id: string) =>
      unwrap(
        api.POST('/api/memory/proposals/{proposal_id}/evaluations', {
          params: { path: { proposal_id: id } },
        }),
      ),
    merge: (id: string, body: MergeBody): Promise<MergeResult> =>
      unwrap(
        api.POST('/api/memory/proposals/{proposal_id}/merge', {
          params: { path: { proposal_id: id } },
          body,
        }),
      ),
    retarget: (id: string, body: RetargetBody): Promise<Proposal> =>
      unwrap(
        api.POST('/api/memory/proposals/{proposal_id}/retargeting', {
          params: { path: { proposal_id: id } },
          body,
        }),
      ),
    promote: (id: string, body: PromoteBody): Promise<Proposal> =>
      unwrap(
        api.POST('/api/memory/proposals/{proposal_id}/promotion', {
          params: { path: { proposal_id: id } },
          body,
        }),
      ),
    checks: async (params: CheckListParams): Promise<Check[]> =>
      (
        await unwrap(
          api.GET('/api/memory/checks', { params: { query: { limit: 200, ...params } } }),
        )
      ).checks,
    check: (id: string): Promise<CheckDetail> =>
      unwrap(api.GET('/api/memory/checks/{check_id}', { params: { path: { check_id: id } } })),
    itemPage: (params: ItemListParams = {}): Promise<ItemPage> =>
      unwrap(api.GET('/api/memory/items', { params: { query: { limit: 200, ...params } } })),
    item: (id: string): Promise<ItemDetail> =>
      unwrap(api.GET('/api/memory/items/{item_id}', { params: { path: { item_id: id } } })),
    itemUsage: (id: string): Promise<UsageResponse> =>
      unwrap(
        api.GET('/api/memory/items/{item_id}/usage', {
          params: { path: { item_id: id }, query: { limit: 200 } },
        }),
      ),
    retire: (id: string, note: string | null): Promise<Item> =>
      unwrap(
        api.POST('/api/memory/items/{item_id}/retire', {
          params: { path: { item_id: id } },
          body: note ? { note } : {},
        }),
      ),
    reach: (scope: string, domainIds: readonly string[]): Promise<ReachPreview> =>
      unwrap(
        api.GET('/api/memory/reach', {
          params: { query: { scope, domain_id: [...domainIds] } },
        }),
      ),
    domains: async (): Promise<Domain[]> => (await unwrap(api.GET('/api/memory/domains'))).domains,
    audiences: (): Promise<ShareTarget[]> => unwrap(api.GET('/api/sharing/groups')),
    openQuestions: async (includeDecided: boolean): Promise<OpenQuestion[]> =>
      (
        await unwrap(
          api.GET('/api/memory/open-questions', {
            params: { query: { include_decided: includeDecided, limit: 200 } },
          }),
        )
      ).questions,
    sourceGaps: (status: SourceGapStatus): Promise<SourceGapPage> =>
      unwrap(api.GET('/api/memory/source-gaps', { params: { query: { status } } })),
    setGapDomain: (id: string, domainId: string | null): Promise<SourceGap> =>
      unwrap(
        api.PUT('/api/memory/source-gaps/{gap_id}/domain', {
          params: { path: { gap_id: id } },
          body: { domain_id: domainId },
        }),
      ),
    mergeGaps: (ids: string[]): Promise<SourceGap> =>
      unwrap(api.POST('/api/memory/source-gaps/merge', { body: { gap_ids: ids } })),
    curatedQuestions: async (): Promise<OpenQuestion[]> =>
      (
        await unwrap(
          api.GET('/api/memory/curated-questions', { params: { query: { limit: 200 } } }),
        )
      ).questions,
    passToOwners: (id: string, reason: string): Promise<Proposal> =>
      unwrap(
        api.POST('/api/memory/proposals/{proposal_id}/decision-owners', {
          params: { path: { proposal_id: id } },
          body: { reason },
        }),
      ),
    cosign: (id: string, domainId: string): Promise<Proposal> =>
      unwrap(
        api.PUT('/api/memory/proposals/{proposal_id}/cosign', {
          params: { path: { proposal_id: id } },
          body: { domain_id: domainId },
        }),
      ),
    answer: (id: string, answer: string): Promise<OpenQuestion> =>
      unwrap(
        api.POST('/api/memory/open-questions/{question_id}/answer', {
          params: { path: { question_id: id } },
          body: { answer },
        }),
      ),
    questionDetail: (id: string): Promise<OpenQuestionDetail> =>
      unwrap(
        api.GET('/api/memory/open-questions/{question_id}', {
          params: { path: { question_id: id } },
        }),
      ),
    draftQuestionAnswer: (id: string): Promise<QuestionDraft> =>
      unwrap(
        api.POST('/api/memory/open-questions/{question_id}/draft', {
          params: { path: { question_id: id } },
        }),
      ),
    resolveQuestion: (id: string, body: QuestionResolutionBody): Promise<QuestionResolution> =>
      unwrap(
        api.POST('/api/memory/open-questions/{question_id}/resolution', {
          params: { path: { question_id: id } },
          body,
        }),
      ),
    improvements: (since: string): Promise<Improvements> =>
      unwrap(api.GET('/api/memory/improvements', { params: { query: { since } } })),
    dismissQuestion: (id: string, note: string | null): Promise<OpenQuestion> =>
      unwrap(
        api.PUT('/api/memory/open-questions/{question_id}/dismissal', {
          params: { path: { question_id: id } },
          body: note ? { note } : {},
        }),
      ),
    pipeline: (days: number): Promise<Pipeline> =>
      unwrap(api.GET('/api/memory/pipeline', { params: { query: { days } } })),
    impact: (days: number): Promise<Impact> =>
      unwrap(api.GET('/api/memory/impact', { params: { query: { days } } })),
    reopenQuestion: async (id: string): Promise<void> => {
      await unwrap(
        api.DELETE('/api/memory/open-questions/{question_id}/dismissal', {
          params: { path: { question_id: id } },
        }),
      )
    },
    mergeQuestions: (ids: string[]): Promise<OpenQuestion> =>
      unwrap(api.POST('/api/memory/open-questions/merge', { body: { question_ids: ids } })),
    splitQuestion: (id: string): Promise<OpenQuestion> =>
      unwrap(
        api.PUT('/api/memory/open-questions/{question_id}/split', {
          params: { path: { question_id: id } },
        }),
      ),
    unsplitQuestion: async (id: string): Promise<void> => {
      await unwrap(
        api.DELETE('/api/memory/open-questions/{question_id}/split', {
          params: { path: { question_id: id } },
        }),
      )
    },
    findings: (status: TopicFinding['status'][]): Promise<TopicFindings> =>
      unwrap(
        api.GET('/api/admin/session-analysis/taxonomy/findings', {
          params: { query: { status, limit: 1000 } },
        }),
      ),
    dismissFinding: (id: string): Promise<TopicFinding> =>
      unwrap(
        api.POST('/api/admin/session-analysis/taxonomy/findings/{finding_id}/dismiss', {
          params: { path: { finding_id: id } },
        }),
      ),
    confirmQuestionDomains: async (ids: string[]): Promise<number> =>
      (
        await unwrap(
          api.POST('/api/memory/open-questions/domain-confirmations', {
            body: { question_ids: ids },
          }),
        )
      ).confirmed,
    confirmGapDomains: async (ids: string[]): Promise<number> =>
      (
        await unwrap(
          api.POST('/api/memory/source-gaps/domain-confirmations', { body: { gap_ids: ids } }),
        )
      ).confirmed,
    setQuestionDomain: (id: string, domainId: string | null): Promise<OpenQuestion> =>
      unwrap(
        api.PUT('/api/memory/open-questions/{question_id}/domain', {
          params: { path: { question_id: id } },
          body: { domain_id: domainId },
        }),
      ),
    dataRequests: (params: DataRequestListParams = {}): Promise<DataRequestPage> =>
      unwrap(api.GET('/api/admin/data-requests', { params: { query: { limit: 200, ...params } } })),
    dataRequest: (id: string): Promise<DataRequestDetail> =>
      unwrap(
        api.GET('/api/admin/data-requests/{request_id}', {
          params: { path: { request_id: id } },
        }),
      ),
    resolveDataRequest: (id: string, body: DataRequestResolution): Promise<DataRequestDetail> =>
      unwrap(
        api.POST('/api/admin/data-requests/{request_id}/resolve', {
          params: { path: { request_id: id } },
          body,
        }),
      ),
    startDataRequest: (id: string): Promise<DataRequestDetail> =>
      unwrap(
        api.POST('/api/admin/data-requests/{request_id}/start', {
          params: { path: { request_id: id } },
        }),
      ),
  }
}

export type ImprovementApi = ReturnType<typeof improvementApi>
