import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

type Schemas = components['schemas']

export type Summary = Schemas['SessionAnalysisSummary']
export type CategoryRow = Schemas['CategoryRow']
export type ThemeRow = Schemas['ThemeRow']
export type TaxonomyAvailability = Schemas['TaxonomyAvailability']
export type FailureTypeRow = Schemas['FailureTypeRow']
export type SentimentRow = Schemas['SentimentRow']
export type SourceRow = Schemas['SourceRow']
export type FacetRow = Schemas['FacetRow']
export type FacetFlag = NonNullable<FacetRow['flags']>[number]
export type FacetPage = Schemas['FacetPage']
export type Audit = Schemas['SessionAnalysisAudit']
export type ToolUsageRow = Schemas['ToolUsageRow']
export type Status = Schemas['SessionAnalysisStatus']
export type RunResult = Schemas['RunResult']
export type PromptDisclosure = Schemas['PromptDisclosure']
export type Extraction =
  Schemas['FaithfulExtraction'] | Schemas['StaleExtraction'] | Schemas['GoneExtraction']
export type TopicsOverview = Schemas['TopicsOverview']
export type Topic = Schemas['Topic']
export type TopicConversation = Schemas['TopicConversation']
export type TopicConversations = Schemas['TopicConversations']
export type RefitResult = Schemas['RefitResult']

export const WINDOWS = ['7', '30', '90'] as const
export type Window = (typeof WINDOWS)[number]
export const CORPORA = ['all', 'chat', 'analyst'] as const
export type Corpus = (typeof CORPORA)[number]
export const UNPLACED = '__unplaced__'
export const UNPLACED_LABEL = 'Unplaced'
export const PAGE_SIZE = 20
export const FLAGGED_PAGE_SIZE = 25

export interface FacetQuery {
  days?: number
  source?: string
  category?: string
  succeeded?: boolean
  sentiment?: string
  failure_type?: string
  flag?: 'any' | FacetFlag
  thread_id?: string
  limit: number
  offset: number
}

function corpusParam(corpus: Corpus): string | undefined {
  return corpus === 'all' ? undefined : corpus
}

export function sessionAnalysisApi(api: ApiClient) {
  return {
    summary: (days: number, corpus: Corpus): Promise<Summary> =>
      unwrap(
        api.GET('/api/admin/session-analysis/summary', {
          params: { query: { days, source: corpusParam(corpus) } },
        }),
      ),
    tools: (days: number, corpus: Corpus): Promise<ToolUsageRow[]> =>
      unwrap(
        api.GET('/api/admin/session-analysis/tools', {
          params: { query: { days, source: corpusParam(corpus) } },
        }),
      ).then((response) => response.rows),
    status: (): Promise<Status> => unwrap(api.GET('/api/admin/session-analysis/status')),
    audit: (days: number, corpus: Corpus): Promise<Audit> =>
      unwrap(
        api.GET('/api/admin/session-analysis/audit', {
          params: { query: { days, source: corpusParam(corpus) } },
        }),
      ),
    facets: (query: FacetQuery): Promise<FacetPage> =>
      unwrap(api.GET('/api/admin/session-analysis/facets', { params: { query } })),
    promptDisclosure: (): Promise<PromptDisclosure> =>
      unwrap(api.GET('/api/admin/session-analysis/prompt-disclosure')),
    run: (): Promise<RunResult> =>
      unwrap(
        api.POST('/api/admin/session-analysis/run', { params: { query: { corpus: 'both' } } }),
      ),
    extraction: (source: string, threadId: string): Promise<Extraction> =>
      unwrap(
        api.GET('/api/admin/session-analysis/facets/{source}/{thread_id}/extraction', {
          params: { path: { source, thread_id: threadId } },
        }),
      ),
    reextract: (source: string, threadId: string): Promise<FacetRow | null> =>
      unwrap(
        api.POST('/api/admin/session-analysis/facets/{source}/{thread_id}/reextract', {
          params: { path: { source, thread_id: threadId } },
        }),
      ).then((response) => response.row ?? null),
    topics: (): Promise<TopicsOverview> => unwrap(api.GET('/api/admin/session-analysis/topics')),
    topic: (topicId: number): Promise<TopicConversations> =>
      unwrap(
        api.GET('/api/admin/session-analysis/topics/{topic_id}', {
          params: { path: { topic_id: topicId }, query: { limit: 20 } },
        }),
      ),
    refit: (): Promise<RefitResult> => unwrap(api.POST('/api/admin/session-analysis/topics/refit')),
  }
}

export type SessionAnalysisApi = ReturnType<typeof sessionAnalysisApi>
