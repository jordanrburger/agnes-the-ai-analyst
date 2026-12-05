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
export type StartedBy = NonNullable<FacetRow['started_by']>
export type StartedByRow = Schemas['StartedByRow']
export type FacetFlag = NonNullable<FacetRow['flags']>[number]
export type FacetPage = Schemas['FacetPage']
export type Audit = Schemas['SessionAnalysisAudit']
export type ToolUsageRow = Schemas['ToolUsageRow']
export type Status = Schemas['SessionAnalysisStatus']
export type SensitivityReport = Schemas['SensitivityReport']
export type HeldSession = Schemas['HeldSession']
export type SensitivityDecision = 'normal' | 'restrict' | 'erase'
export type RatingsPage = Schemas['RatingsPage']
export type Rating = Schemas['RatingOut']
export type BackfillWindow = Schemas['BackfillWindow']
export type BackfillEstimate = Schemas['BackfillEstimateOut']
export type BackfillResult = Schemas['BackfillResult']
export type RunResult = Schemas['RunResult']
export type RunEstimate = Schemas['BackfillEstimate']
export type PromptDisclosure = Schemas['PromptDisclosure']
export type Extraction =
  | Schemas['FaithfulExtraction']
  | Schemas['StaleExtraction']
  | Schemas['GoneExtraction']
export type TopicsOverview = Schemas['TopicsOverview']
export type Topic = Schemas['Topic']
export type TopicConversation = Schemas['TopicConversation']
export type TopicConversations = Schemas['TopicConversations']
export type RefitResult = Schemas['RefitResult']
export type TaxonomyTree = Schemas['TaxonomyTree']
export type TaxonomyNode = Schemas['TaxonomyNode']
export type TaxonomyLevel = TaxonomyNode['level']
export type TaxonomyNodeHealth = Schemas['TaxonomyNodeHealth']
export type TaxonomyNodeDetail = Schemas['TaxonomyNodeDetail']
export type TaxonomyConversation = Schemas['TaxonomyConversation']
export type TaxonomyEvent = Schemas['TaxonomyEvent']
export type TaxonomyEditResult = Schemas['TaxonomyEditResult']
export type RebuildResult = Schemas['RebuildResult']
export type LiveFindings = Schemas['TopicFindings']
export type History = Schemas['SessionAnalysisHistory']
export type HistoryWeek = Schemas['SessionAnalysisHistoryWeek']
export type Snapshot = Schemas['SessionAnalysisSnapshot']
export type SnapshotSummary = Schemas['SessionAnalysisSnapshotSummary']
export type SnapshotList = Schemas['SessionAnalysisSnapshotList']
export type SnapshotCounts = Schemas['SessionAnalysisSnapshotCounts']
export type SnapshotComparison = Schemas['SessionAnalysisSnapshotComparison']
export type ThemeChange = Schemas['SessionAnalysisThemeChange']

export const MEMORY_SIGNALS = [
  'knowledge_missing',
  'source_gap',
  'user_corrected',
  'user_taught',
] as const
export type MemorySignalKind = (typeof MEMORY_SIGNALS)[number]

export const TREND_RANGES = ['4w', '3m', 'launch', 'all'] as const
export type TrendRange = (typeof TREND_RANGES)[number]
export type ExportFormat = 'markdown' | 'csv'

export function snapshotExportHref(id: string, format: ExportFormat): string {
  return `/api/admin/session-analysis/snapshots/${encodeURIComponent(id)}/download?format=${format}`
}

export const WINDOWS = ['7', '30', '90'] as const
export type Window = (typeof WINDOWS)[number]
export const CORPORA = ['all', 'chat', 'analyst'] as const
export type Corpus = (typeof CORPORA)[number]
export const UNPLACED = '__unplaced__'
export const UNPLACED_LABEL = 'Unplaced'
export const PAGE_SIZE = 20
export const NODE_SAMPLE = 10
export const EVENTS_LIMIT = 1000
export const FLAGGED_PAGE_SIZE = 25

export interface FacetQuery {
  days?: number
  source?: string
  category?: string
  succeeded?: boolean
  correct_refusal?: boolean
  sentiment?: string
  failure_type?: string
  flag?: 'any' | FacetFlag
  thread_id?: string
  q?: string
  theme?: string
  topic?: string
  started_by?: StartedBy
  user_id?: string
  agent_id?: string
  signal?: MemorySignalKind
  memory_reached?: boolean
  limit: number
  offset: number
}

export interface Audience {
  started_by?: StartedBy
  user_id?: string
  agent_id?: string
}

function corpusParam(corpus: Corpus): string | undefined {
  return corpus === 'all' ? undefined : corpus
}

export function sessionAnalysisApi(api: ApiClient) {
  return {
    summary: (days: number, corpus: Corpus, audience: Audience = {}): Promise<Summary> =>
      unwrap(
        api.GET('/api/admin/session-analysis/summary', {
          params: { query: { days, source: corpusParam(corpus), ...audience } },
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
    sensitivity: (days: number): Promise<SensitivityReport> =>
      unwrap(api.GET('/api/admin/session-analysis/sensitivity', { params: { query: { days } } })),
    sensitivityRatings: (offset: number, limit: number, q?: string): Promise<RatingsPage> =>
      unwrap(
        api.GET('/api/admin/session-analysis/sensitivity/ratings', {
          params: { query: { offset, limit, ...(q ? { q } : {}) } },
        }),
      ),
    sensitivityBackfillEstimate: (window: BackfillWindow): Promise<BackfillEstimate> =>
      unwrap(
        api.POST('/api/admin/session-analysis/sensitivity/backfill/estimate', { body: window }),
      ),
    sensitivityBackfill: (window: BackfillWindow): Promise<BackfillResult> =>
      unwrap(api.POST('/api/admin/session-analysis/sensitivity/backfill', { body: window })),
    overrideSensitivity: (source: string, threadId: string, decision: SensitivityDecision | null) =>
      unwrap(
        api.PUT('/api/admin/session-analysis/sensitivity/{source}/{thread_id}/override', {
          params: { path: { source, thread_id: threadId } },
          body: { decision },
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
    runEstimate: (conversations: number): Promise<RunEstimate> =>
      unwrap(
        api.POST('/api/admin/session-analysis/backfill/estimate', {
          params: { query: { conversations } },
        }),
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
    refit: (cold = false): Promise<RefitResult> =>
      unwrap(
        api.POST('/api/admin/session-analysis/topics/refit', {
          params: { query: cold ? { cold } : {} },
        }),
      ),
    taxonomy: (days: number, trendRange: TrendRange): Promise<TaxonomyTree> =>
      unwrap(
        api.GET('/api/admin/session-analysis/taxonomy', {
          params: { query: { days, trend: true, trend_range: trendRange } },
        }),
      ),
    history: (range: TrendRange): Promise<History> =>
      unwrap(api.GET('/api/admin/session-analysis/history', { params: { query: { range } } })),
    snapshots: async (): Promise<SnapshotSummary[]> => {
      const rows: SnapshotSummary[] = []
      let offset: number | null = 0
      while (offset !== null) {
        const page: SnapshotList = await unwrap(
          api.GET('/api/admin/session-analysis/snapshots', {
            params: { query: { limit: 200, offset } },
          }),
        )
        rows.push(...page.snapshots)
        offset = page.next_offset ?? null
      }
      return rows
    },
    takeSnapshot: (body: { label?: string; as_of?: string }): Promise<Snapshot> =>
      unwrap(api.POST('/api/admin/session-analysis/snapshots', { body })),
    snapshot: (id: string): Promise<Snapshot> =>
      unwrap(
        api.GET('/api/admin/session-analysis/snapshots/{snapshot_id}', {
          params: { path: { snapshot_id: id } },
        }),
      ),
    compareSnapshots: (before: string, after: string): Promise<SnapshotComparison> =>
      unwrap(
        api.GET('/api/admin/session-analysis/snapshots/compare', {
          params: { query: { before, after } },
        }),
      ),
    node: (nodeId: string, days: number): Promise<TaxonomyNodeDetail> =>
      unwrap(
        api.GET('/api/admin/session-analysis/taxonomy/nodes/{node_id}', {
          params: { path: { node_id: nodeId }, query: { days, limit: NODE_SAMPLE } },
        }),
      ),
    events: (query: {
      since?: string
      until?: string
      node_id?: string
      limit?: number
    }): Promise<TaxonomyEvent[]> =>
      unwrap(api.GET('/api/admin/session-analysis/taxonomy/events', { params: { query } })).then(
        (response) => response.events,
      ),
    rename: (
      nodeId: string,
      name: string,
      description: string | null,
    ): Promise<TaxonomyEditResult> =>
      unwrap(
        api.POST('/api/admin/session-analysis/taxonomy/nodes/{node_id}/rename', {
          params: { path: { node_id: nodeId } },
          body: { name, description },
        }),
      ),
    move: (nodeId: string, parentId: string): Promise<TaxonomyEditResult> =>
      unwrap(
        api.POST('/api/admin/session-analysis/taxonomy/nodes/{node_id}/move', {
          params: { path: { node_id: nodeId } },
          body: { parent_id: parentId },
        }),
      ),
    merge: (nodeId: string, intoId: string): Promise<TaxonomyEditResult> =>
      unwrap(
        api.POST('/api/admin/session-analysis/taxonomy/nodes/{node_id}/merge', {
          params: { path: { node_id: nodeId } },
          body: { into_id: intoId },
        }),
      ),
    retire: (nodeId: string): Promise<TaxonomyEditResult> =>
      unwrap(
        api.POST('/api/admin/session-analysis/taxonomy/nodes/{node_id}/retire', {
          params: { path: { node_id: nodeId } },
        }),
      ),
    liveFindings: (): Promise<LiveFindings['findings']> =>
      unwrap(
        api.GET('/api/admin/session-analysis/taxonomy/findings', {
          params: { query: { status: ['open', 'acted'], limit: 200 } },
        }),
      ).then((response) => response.findings),
    rebuild: (): Promise<RebuildResult> =>
      unwrap(api.POST('/api/admin/session-analysis/taxonomy/rebuilds')),
  }
}

export type SessionAnalysisApi = ReturnType<typeof sessionAnalysisApi>
