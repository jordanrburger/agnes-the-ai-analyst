import { byUrgency, type NoteItem } from '../../patterns/Note'
import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import {
  FactList,
  KpiTiles,
  Note,
  StateView,
  TimeRange,
  ViewTabs,
  type DateRangeValue,
  type DetailHeader,
  type DetailSection,
  type TimeRangeOption,
  Timestamp,
} from '../../patterns'
import {
  CORPORA,
  UNPLACED,
  WINDOWS,
  type Corpus,
  type FacetFlag,
  type FacetRow,
  type SessionAnalysisApi,
  type Status,
  type Summary,
  type Topic,
  type Window,
} from './api'
import { attentionSection, type AttentionContext } from './attention'
import { AuditTiles, CheckTabs, FlaggedTable, useAudit } from './audit'
import { sensitivitySections, useSensitivity } from './sensitivity'
import {
  AudienceChips,
  AudienceFilter,
  ConversationSearch,
  ConversationsBody,
  conversationsMeta,
  FilterControl,
  type ConversationFilters,
  type useConversations,
} from './conversations'
import { fmtN, sourceLabel } from './format'
import {
  CategoriesTable,
  CategoriesUnavailable,
  ThemesTable,
  categoryActions,
  FailureTable,
  headlineTiles,
  SentimentTable,
  SourceTable,
  StartedByTable,
  toolErrorFooter,
  ToolsTable,
  TrendTiles,
  BrainUseTiles,
  type CategoryOrdering,
} from './overview'
import { hrefFor, type Resolved, type SaSearch, type View } from './search'
import {
  ChangesControls,
  ChangesList,
  TaxonomyActions,
  TaxonomyTable,
  taxonomyFacts,
  taxonomyFind,
  type TaxonomyIndex,
  type useTaxonomy,
  type useTaxonomyEvents,
} from './taxonomy'
import { RefitButton, TopicsBody, type useTopics } from './topics'
import {
  HistoryBody,
  HistoryRange,
  SnapshotActions,
  SnapshotFind,
  SnapshotsBody,
  historyMeta,
  snapshotsOff,
  type useHistory,
  type useSnapshots,
} from './history'
import { pluralize } from '../../patterns/pluralize'

const SUBTITLE =
  'What conversations are about, whether they succeeded, and why they didn’t — aggregated across chat and analyst sessions. The tiles reflect the selected window; trends cover the same window, per day.'

const WINDOW_OPTIONS: TimeRangeOption<Window>[] = WINDOWS.map((days) => ({
  value: days,
  label: `${days}d`,
  title: `Last ${days} days`,
}))

const CORPUS_LABELS: Record<Corpus, string> = { all: 'All', chat: 'Chat', analyst: 'Analyst' }

const CORPUS_OPTIONS: TimeRangeOption<Corpus>[] = CORPORA.map((corpus) => ({
  value: corpus,
  label: CORPUS_LABELS[corpus],
  title: corpus === 'all' ? 'Chat and analyst' : `${CORPUS_LABELS[corpus]} conversations only`,
}))

function countsEveryone(search: SaSearch): string {
  return search.started || search.person || search.agent
    ? ' Counts every conversation: the Started by, Person and Agent filters do not reach this section.'
    : ''
}

const VIEW_LABELS: Record<View, string> = {
  overview: 'Overview',
  conversations: 'Conversations',
  audit: 'Audit',
  sensitivity: 'Sensitivity',
}

export interface PageContext {
  client: SessionAnalysisApi
  search: SaSearch
  resolved: Resolved
  setSearch: (patch: SaSearch) => void
  status: Status | undefined
  running: boolean
  onRun: () => void
  onPrompt: () => void
  filters: ConversationFilters
  audience: ConversationFilters
  conversations: ReturnType<typeof useConversations>
  audit: ReturnType<typeof useAudit>
  sensitivity: ReturnType<typeof useSensitivity>
  topics: ReturnType<typeof useTopics>
  openKey: string | null
  onOpen: (row: FacetRow) => void
  openTopic: number | null
  onOpenTopic: (topic: Topic) => void
  categoryTerm: string
  setCategoryTerm: (term: string) => void
  ordering: CategoryOrdering
  setOrdering: (ordering: CategoryOrdering) => void
  hierarchy: boolean
  attention: Omit<
    AttentionContext,
    'summary' | 'status' | 'hierarchy' | 'search' | 'resolved'
  > | null
  taxonomy: ReturnType<typeof useTaxonomy>
  history: ReturnType<typeof useHistory>
  snapshots: ReturnType<typeof useSnapshots>
  index: TaxonomyIndex | null
  openNode: string | null
  onOpenNode: (nodeId: string) => void
  changes: {
    range: DateRangeValue
    onRange: (range: DateRangeValue) => void
    term: string
    setTerm: (term: string) => void
    query: ReturnType<typeof useTaxonomyEvents>
  }
}

function scheduleHint(status: Status): string {
  return status.enabled
    ? 'Schedule changes apply within about a minute; "Run now" works immediately.'
    : 'Turn it on in Configure; the schedule starts within about a minute.'
}

function waitingValue(status: Status): ReactNode {
  const count = fmtN(status.waiting_count)
  if (!status.waiting_count || !status.oldest_waiting_at) return count
  return (
    <>
      {count}, the oldest from <Timestamp value={status.oldest_waiting_at} />
    </>
  )
}

export function sessionAnalysisHeader(ctx: PageContext): DetailHeader {
  const { status } = ctx
  return {
    eyebrow: 'Activity center',
    title: 'Session analysis',
    subtitle: SUBTITLE,
    status: status
      ? {
          label: status.enabled ? 'On' : 'Off',
          tone: status.enabled ? 'ready' : 'stopped',
          hint: scheduleHint(status),
        }
      : undefined,
    facts: status
      ? [
          {
            label: 'Runs every',
            value:
              status.interval_label ||
              (status.interval_minutes ? `${status.interval_minutes} min` : '—'),
          },
          { label: 'Sources', value: status.corpora.map(sourceLabel).join(' + ') || '—' },
          { label: 'Model', value: status.model || '—' },
          {
            label: 'Per run',
            value: status.max_conversations_per_run
              ? `${status.max_conversations_per_run} max`
              : '—',
          },
          {
            label: 'Last analyst run',
            value: status.last_analyst_run ? (
              <Timestamp value={status.last_analyst_run} />
            ) : (
              'never'
            ),
          },
          ...(status.waiting_count == null
            ? []
            : [{ label: 'Sessions waiting', value: waitingValue(status) }]),
        ]
      : undefined,
    secondaryAction: (
      <Button variant="secondary" onClick={ctx.onPrompt}>
        Prompt & vocabularies
      </Button>
    ),
    primaryAction: (
      <Button
        variant="primary"
        disabled={ctx.running}
        disabledReason={
          status && !status.enabled
            ? 'Session analysis is off'
            : !status
              ? 'Loading status…'
              : undefined
        }
        onClick={ctx.onRun}
      >
        {ctx.running ? 'Running…' : 'Run now'}
      </Button>
    ),
    menu: [{ label: 'Configure', href: '/admin/server-config#session_analysis' }],
  }
}

const FAILURE_REASONS: Record<NonNullable<Status['last_failure']>['kind'], string> = {
  model_not_found: 'the provider does not serve model',
  auth: 'the provider rejected the credentials for model',
  quota_exhausted: 'the provider budget is spent for model',
}

function failureItem(failure: NonNullable<Status['last_failure']>): NoteItem {
  return {
    id: 'facet-failure',
    tone: 'warn',
    title: 'Facet extraction is failing',
    detail: (
      <>
        The {failure.corpus} run failed: {FAILURE_REASONS[failure.kind]} {failure.model} (
        {failure.kind.replaceAll('_', ' ')}), last <Timestamp value={failure.at} empty="recently" />
        . No {failure.corpus} conversations are analyzed until it is fixed.
      </>
    ),
    action: { label: 'Check the model', href: '/admin/server-config#session_analysis' },
  }
}

export function sessionAnalysisNotes(summary: Summary, status: Status | undefined): ReactNode {
  const failure = status?.last_failure
  if (summary.enabled && !failure) return null
  const items: NoteItem[] = []
  if (failure) items.push(failureItem(failure))
  if (!summary.enabled)
    items.push({
      id: 'analysis-off',
      tone: 'neutral',
      title: 'Session analysis is off',
      detail:
        'Turn it on in Configure to start extracting facets; the schedule starts within about a minute. Rows already stored are still shown below.',
      action: { label: 'Configure', href: '/admin/server-config#session_analysis' },
    })
  return <Note items={byUrgency(items)} />
}

function windowSection(summary: Summary, ctx: PageContext): DetailSection {
  const { resolved, search, setSearch } = ctx
  return {
    id: 'window',
    title: 'This window',
    frame: false,
    meta: `Last ${resolved.days} days · ${CORPUS_LABELS[resolved.corpus].toLowerCase()} conversations`,
    actions: (
      <>
        <TimeRange
          value={String(resolved.days) as Window}
          options={WINDOW_OPTIONS}
          onChange={(days) =>
            setSearch({
              days: days === '30' ? undefined : (Number(days) as 7 | 90),
              thread: undefined,
              source: undefined,
            })
          }
        />
        <TimeRange
          label="Source"
          value={resolved.corpus}
          options={CORPUS_OPTIONS}
          onChange={(corpus) =>
            setSearch({
              corpus: corpus === 'all' ? undefined : corpus,
              thread: undefined,
              source: undefined,
            })
          }
        />
        <AudienceFilter filters={ctx.audience} />
      </>
    ),
    body: (
      <>
        <AudienceChips filters={ctx.audience} />
        <KpiTiles label="Session analysis metrics" tiles={headlineTiles(summary)} columns={4} />
        <ViewTabs
          views={(['overview', 'conversations', 'audit', 'sensitivity'] as View[])
            .filter(
              (view) =>
                view !== 'sensitivity' || ctx.status?.sensitivity_enabled || resolved.view === view,
            )
            .map((view) => ({
              id: view,
              label: VIEW_LABELS[view],
              href: hrefFor({
                ...search,
                view: view === 'overview' ? undefined : view,
                page: undefined,
              }),
            }))}
          activeId={resolved.view}
          onSelect={(id) =>
            setSearch({ view: id === 'overview' ? undefined : (id as Exclude<View, 'overview'>) })
          }
        />
      </>
    ),
  }
}

function categoriesSection(
  summary: Summary,
  ctx: PageContext,
  term: string,
  setTerm: (term: string) => void,
): DetailSection {
  return {
    id: 'categories',
    title: 'Categories',
    meta: 'What the work is, what it costs, where it breaks — select a row to read its conversations.',
    actions: categoryActions({
      rows: summary.by_category,
      term,
      setTerm,
      ordering: ctx.ordering,
      setOrdering: ctx.setOrdering,
    }),
    body: (
      <CategoriesTable
        rows={summary.by_category}
        term={term}
        ordering={ctx.ordering}
        onOpen={(category) => showConversations(ctx, { category })}
      />
    ),
    footer: toolErrorFooter(summary.by_category),
  }
}

function taxonomySections(summary: Summary, ctx: PageContext): DetailSection[] {
  if (!summary.taxonomy.available)
    return [
      {
        id: 'categories',
        title: 'Themes and categories',
        body: (
          <CategoriesUnavailable
            taxonomy={summary.taxonomy}
            analysisOn={summary.enabled}
            clusteringOn={ctx.status?.clustering.available ?? false}
          />
        ),
      },
    ]
  return [
    {
      id: 'themes',
      title: 'Themes',
      meta: "The broadest grouping of what the work is, discovered from this instance's conversations.",
      body: <ThemesTable rows={summary.by_theme} />,
    },
    categoriesSection(summary, ctx, ctx.categoryTerm, ctx.setCategoryTerm),
  ]
}

function showConversations(ctx: PageContext, filter: SaSearch) {
  ctx.setSearch({
    view: 'conversations',
    theme: undefined,
    category: undefined,
    topic: undefined,
    outcome: undefined,
    sentiment: undefined,
    failure: undefined,
    quality: undefined,
    q: undefined,
    thread: undefined,
    source: undefined,
    ...filter,
  })
}

function hierarchyBody(ctx: PageContext): ReactNode {
  const { taxonomy, index } = ctx
  if (taxonomy.isPending)
    return <StateView state="loading" message="Loading the Conversation Taxonomy…" />
  if (taxonomy.isError || !index)
    return (
      <StateView
        state="failed"
        message="Could not load the Conversation Taxonomy. Reload the page to try again."
      />
    )
  return (
    <>
      <FactList layout="grid" facts={taxonomyFacts(index, ctx.topics.data)} />
      <TaxonomyTable
        index={index}
        trendRange={ctx.resolved.range}
        term={ctx.categoryTerm}
        selectedId={ctx.openNode}
        onOpen={(node) => ctx.onOpenNode(node.id)}
        onClear={() => ctx.setCategoryTerm('')}
      />
    </>
  )
}

function hierarchySections(summary: Summary, ctx: PageContext): DetailSection[] {
  const { index, changes } = ctx
  return [
    {
      id: 'themes',
      title: 'Themes',
      meta: "The broadest grouping of what the work is, discovered from this instance's conversations. Unplaced is the conversations with no Category. Select a Theme for its detail.",
      body: (
        <ThemesTable
          rows={summary.by_theme}
          selectedId={ctx.openNode}
          onOpen={(id) =>
            id === UNPLACED ? showConversations(ctx, { category: UNPLACED }) : ctx.onOpenNode(id)
          }
        />
      ),
    },
    {
      id: 'taxonomy',
      title: 'Conversation Taxonomy',
      meta: `Every Theme, Category and Topic with its conversations and health over the last ${ctx.resolved.days} days, across chat and analyst. Select a row for its detail.${countsEveryone(ctx.search)}`,
      actions: (
        <>
          {index && taxonomyFind(index, ctx.categoryTerm, ctx.setCategoryTerm)}
          <TaxonomyActions client={ctx.client} topics={ctx.topics.data} />
        </>
      ),
      body: hierarchyBody(ctx),
    },
    categoriesSection(summary, ctx, ctx.search.catfind ?? '', (term) =>
      ctx.setSearch({ catfind: term || undefined }),
    ),
    {
      id: 'changes',
      title: 'What changed',
      meta: 'Topics that appeared, split, merged, went quiet or were retired, and every admin edit.',
      actions: (
        <ChangesControls
          range={changes.range}
          onRange={changes.onRange}
          count={changes.query.data?.length ?? 0}
          term={changes.term}
          setTerm={changes.setTerm}
        />
      ),
      body: index ? (
        <ChangesList
          index={index}
          query={changes.query}
          term={changes.term}
          onOpen={ctx.onOpenNode}
        />
      ) : ctx.taxonomy.isError ? (
        <StateView
          state="failed"
          message="Could not load what changed, because the Conversation Taxonomy did not load. Reload the page to try again."
        />
      ) : (
        <StateView state="loading" message="Loading what changed…" />
      ),
    },
  ]
}

function overviewSections(summary: Summary, ctx: PageContext): DetailSection[] {
  const { resolved, client } = ctx
  const hierarchy = ctx.hierarchy && summary.taxonomy.available
  return [
    ...(ctx.attention
      ? [
          attentionSection({
            ...ctx.attention,
            summary,
            status: ctx.status,
            hierarchy,
            search: ctx.search,
            resolved,
          }),
        ]
      : []),
    {
      id: 'trends',
      title: 'Daily trends',
      frame: false,
      meta: `Last ${resolved.days} days · per day`,
      body: <TrendTiles summary={summary} />,
    },
    ...(summary.brain_use
      ? [
          {
            id: 'brain-use',
            title: 'Brain definitions',
            frame: false,
            meta: `Last ${resolved.days} days · used and accepted`,
            body: <BrainUseTiles brainUse={summary.brain_use} />,
          },
        ]
      : []),
    {
      id: 'history',
      title: 'Success over time',
      frame: false,
      meta: historyMeta(ctx.history.data, resolved.range),
      actions: (
        <HistoryRange
          value={resolved.range}
          onChange={(range) => ctx.setSearch({ range: range === '4w' ? undefined : range })}
        />
      ),
      body: <HistoryBody query={ctx.history} />,
    },
    ...(snapshotsOff(ctx.snapshots)
      ? []
      : [
          {
            id: 'snapshots',
            title: 'Snapshots',
            meta: 'Dated records of adoption and success by Theme, to compare and export for a report.',
            actions: (
              <>
                <SnapshotFind
                  snapshots={ctx.snapshots.data ?? []}
                  term={ctx.search.snapfind ?? ''}
                  onChange={(term) => ctx.setSearch({ snapfind: term || undefined })}
                />
                <SnapshotActions
                  client={client}
                  snapshots={ctx.snapshots.data ?? []}
                  term={ctx.search.snapfind ?? ''}
                  onTerm={(term) => ctx.setSearch({ snapfind: term || undefined })}
                />
              </>
            ),
            body: (
              <SnapshotsBody
                query={ctx.snapshots}
                term={ctx.search.snapfind ?? ''}
                onClear={() => ctx.setSearch({ snapfind: undefined })}
              />
            ),
          },
        ]),
    ...(hierarchy ? hierarchySections(summary, ctx) : taxonomySections(summary, ctx)),
    {
      id: 'failures',
      title: 'Why conversations failed',
      meta: 'Select a row to read those conversations.',
      body: (
        <FailureTable
          rows={summary.by_failure_type}
          onOpen={(failure) => showConversations(ctx, { failure })}
        />
      ),
    },
    {
      id: 'sentiment',
      title: 'Sentiment in multi-turn conversations',
      meta: 'Select a row to read those conversations.',
      body: (
        <SentimentTable
          rows={summary.by_sentiment}
          onOpen={(sentiment) => showConversations(ctx, { sentiment })}
        />
      ),
    },
    { id: 'corpus', title: 'By source', body: <SourceTable rows={summary.by_source} /> },
    {
      id: 'started-by',
      title: 'Started by',
      meta: 'People asked in chat or a signed-in session. Automated means a schedule, webhook, delegation, workflow or task started it. API means a call with an access token, from a person or a script.',
      body: <StartedByTable rows={summary.by_started_by ?? []} />,
    },
    {
      id: 'tools',
      title: 'Most-used tools',
      meta: countsEveryone(ctx.search).trim() || undefined,
      body: <ToolsTable client={client} days={resolved.days} corpus={resolved.corpus} />,
    },
    ...(hierarchy
      ? []
      : [
          {
            id: 'topics',
            title: 'Topics',
            meta: `Clusters over conversation embeddings — select a topic to read its conversations.${countsEveryone(ctx.search)}`,
            actions: <RefitButton client={client} topics={ctx.topics.data} />,
            body: (
              <TopicsBody query={ctx.topics} openTopic={ctx.openTopic} onOpen={ctx.onOpenTopic} />
            ),
          },
        ]),
  ]
}

function conversationSections(ctx: PageContext): DetailSection[] {
  const { search, conversations, filters } = ctx
  return [
    {
      id: 'conversations',
      title: 'Conversations',
      meta: conversationsMeta(search, conversations.query.data?.total),
      actions: (
        <>
          {ctx.hierarchy && <ConversationSearch search={search} setSearch={ctx.setSearch} />}
          <FilterControl filters={filters} rows={conversations.query.data?.rows ?? []} />
        </>
      ),
      body: (
        <ConversationsBody
          search={search}
          setSearch={ctx.setSearch}
          filters={filters}
          conversations={conversations}
          openKey={ctx.openKey}
          onOpen={ctx.onOpen}
        />
      ),
    },
  ]
}

function auditSections(ctx: PageContext): DetailSection[] {
  const { audit, resolved, search, client } = ctx
  return [
    {
      id: 'quality',
      title: 'Extraction quality',
      frame: false,
      meta: audit.data
        ? `${pluralize(audit.data.total, 'conversation', 'conversations')} in the last ${audit.data.days} days — can these numbers be trusted?${countsEveryone(search)}`
        : undefined,
      body: audit.isPending ? (
        <StateView state="loading" message="Loading the audit…" />
      ) : audit.isError ? (
        <StateView state="failed" message="Failed to load the audit." />
      ) : (
        <AuditTiles audit={audit.data} />
      ),
    },
    {
      id: 'flagged',
      title: 'Flagged conversations',
      meta: audit.data
        ? `${fmtN(audit.data.flagged)} flagged — pick a check to see only its rows.`
        : undefined,
      body: (
        <>
          {audit.data && (
            <CheckTabs
              audit={audit.data}
              search={search}
              onSelect={(check: FacetFlag | undefined) => ctx.setSearch({ check })}
            />
          )}
          <FlaggedTable
            client={client}
            days={resolved.days}
            corpus={resolved.corpus}
            check={search.check}
            page={search.page ?? 1}
            openKey={ctx.openKey}
            onOpen={ctx.onOpen}
          />
        </>
      ),
    },
  ]
}

export function sessionAnalysisSections(summary: Summary, ctx: PageContext): DetailSection[] {
  const rest =
    ctx.resolved.view === 'conversations'
      ? conversationSections(ctx)
      : ctx.resolved.view === 'audit'
        ? auditSections(ctx)
        : ctx.resolved.view === 'sensitivity'
          ? sensitivitySections(ctx)
          : overviewSections(summary, ctx)
  return [windowSection(summary, ctx), ...rest]
}
