import { Badge, Button } from '@keboola/design'
import { useMutation, useQuery } from '@tanstack/react-query'
import { errorDetail } from '../../api/errors'
import {
  FactList,
  IndexBody,
  Note,
  SidePanel,
  StateView,
  Timestamp,
  type Column,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import type { SessionAnalysisApi, Topic, TopicConversation, TopicsOverview } from './api'
import { OutcomeChip } from './conversations'
import { fmtDistance, fmtN, pct, sourceLabel } from './format'

export function useTopics(client: SessionAnalysisApi) {
  return useQuery({
    queryKey: ['admin-session-analysis', 'topics'],
    queryFn: () => client.topics(),
  })
}

function sources(topic: Topic): string {
  const entries = Object.entries(topic.by_source ?? {}).sort((a, b) => b[1] - a[1])
  if (entries.length === 0) return '—'
  return entries
    .map(([source, count]) => `${sourceLabel(source)} ${pct(count, topic.size)}%`)
    .join(' · ')
}

function topicName(topic: Topic): string {
  return topic.provisional_name || `Topic ${topic.topic_id}`
}

function topicColumns(total: number): Column<Topic>[] {
  return [
    {
      id: 'topic',
      header: 'Topic',
      cell: (topic) => (
        <span className="tw:flex tw:items-center tw:gap-2">
          <span>{topicName(topic)}</span>
          {topic.is_misc && (
            <Badge variant="pill" color="gray-inverse">
              Misc
            </Badge>
          )}
        </span>
      ),
    },
    { id: 'size', header: 'Size', cell: (topic) => fmtN(topic.size) },
    { id: 'share', header: 'Share', cell: (topic) => `${pct(topic.size, total)}%` },
    { id: 'distance', header: 'Spread', cell: (topic) => fmtDistance(topic.mean_distance) },
    { id: 'sources', header: 'Sources', cell: sources },
    {
      id: 'medoid',
      header: 'Most typical conversation',
      cell: (topic) =>
        topic.medoid_source && topic.medoid_thread_id
          ? `${topic.medoid_source} · ${topic.medoid_thread_id}`
          : '—',
    },
  ]
}

export function fitModeLabel(mode: string | null | undefined): string {
  return mode === 'warm' ? 'Updated from the previous Topics' : 'Grouped again from scratch'
}

export function runFacts(data: TopicsOverview) {
  const { run, drift } = data
  return [
    { label: 'Last grouped', value: run ? <Timestamp value={run.completed_at} /> : 'never' },
    { label: 'How', value: run ? fitModeLabel(run.fit_mode) : '—' },
    { label: 'Topics', value: run ? fmtN(data.topics.length) : '—' },
    {
      label: 'Conversations',
      value: run?.n_conversations != null ? fmtN(run.n_conversations) : '—',
    },
    {
      label: 'Added since then',
      value: drift.total
        ? `${fmtN(drift.incremental)} / ${fmtN(drift.total)} (${pct(drift.incremental, drift.total)}%)`
        : '—',
    },
    {
      label: 'Waiting for processing',
      value: `${fmtN(data.pending_embeddings)} analyzed, not yet ready to group`,
    },
  ]
}

export function RefitButton({
  client,
  topics,
}: {
  client: SessionAnalysisApi
  topics: TopicsOverview | undefined
}) {
  const refit = useMutation({
    mutationFn: () => client.refit(),
    onSuccess: (result) =>
      result.status === 'enqueued'
        ? toast.success('Refit queued — reload in a bit to see the new run.')
        : toast.info(result.reason || 'Refit skipped.'),
    onError: (error) => toast.error(`Could not start the refit: ${errorDetail(error)}`),
  })
  const reason = topics && !topics.refit_available ? topics.refit_reason : null
  return (
    <Button
      variant="secondary"
      disabled={refit.isPending}
      disabledReason={
        !topics
          ? 'Loading topics…'
          : (reason ?? (topics.refit_available ? undefined : 'Refit is not available.'))
      }
      onClick={() => refit.mutate()}
    >
      {refit.isPending ? 'Requesting…' : 'Refit topics'}
    </Button>
  )
}

export function TopicsBody({
  query,
  openTopic,
  onOpen,
}: {
  query: ReturnType<typeof useTopics>
  openTopic: number | null
  onOpen: (topic: Topic) => void
}) {
  if (query.isPending) return <StateView state="loading" message="Loading topics…" />
  if (query.isError) return <StateView state="failed" message="Could not load topics." />
  const data = query.data
  if (!data.available) {
    return (
      <StateView
        state="empty"
        message={data.reason || 'Topics appear once session analysis has run.'}
      />
    )
  }
  const total = data.topics.reduce((sum, topic) => sum + topic.size, 0)
  return (
    <>
      <FactList layout="grid" facts={runFacts(data)} />
      <IndexBody<Topic>
        columns={topicColumns(total)}
        rows={data.topics}
        rowKey={(topic) => String(topic.topic_id)}
        selectedKey={openTopic == null ? null : String(openTopic)}
        state={data.topics.length === 0 ? 'empty' : 'ready'}
        tableClassName="ds-table"
        onRowActivate={onOpen}
        messages={{
          loading: 'Loading topics…',
          empty: data.run
            ? 'No topics in the active run.'
            : 'No completed run yet — use "Refit topics" to start one.',
        }}
      />
    </>
  )
}

const MEMBER_COLUMNS: Column<TopicConversation>[] = [
  {
    id: 'conversation',
    header: 'Conversation',
    cell: (row) => (
      <span className="tw:flex tw:items-center tw:gap-2">
        <span>{row.task_label || row.task_summary || `${row.source} · ${row.thread_id}`}</span>
        {row.is_medoid && (
          <Badge variant="pill" color="gray-inverse">
            Most typical
          </Badge>
        )}
      </span>
    ),
  },
  {
    id: 'succeeded',
    header: 'Outcome',
    cell: (row) => <OutcomeChip succeeded={row.task_succeeded} />,
  },
  { id: 'distance', header: 'Distance from typical', cell: (row) => fmtDistance(row.distance) },
]

function TopicMembers({
  client,
  topicId,
  size,
}: {
  client: SessionAnalysisApi
  topicId: number
  size: number
}) {
  const query = useQuery({
    queryKey: ['admin-session-analysis', 'topic', topicId],
    queryFn: () => client.topic(topicId),
  })
  if (query.isPending) return <StateView state="loading" message="Loading this topic…" />
  if (query.isError) return <StateView state="failed" message="Could not load this topic." />
  if (query.data.reason) return <Note tone="neutral">{query.data.reason}</Note>
  const rows = query.data.conversations
  return (
    <IndexBody
      columns={MEMBER_COLUMNS}
      rows={rows}
      rowKey={(row) => `${row.source}/${row.thread_id}`}
      state={rows.length === 0 ? 'empty' : 'ready'}
      tableClassName="ds-table"
      messages={{ loading: 'Loading this topic…', empty: 'No conversations in this topic yet.' }}
      footer={
        size > rows.length && rows.length > 0
          ? `Showing the ${fmtN(rows.length)} most typical conversations, of ${fmtN(size)}.`
          : null
      }
    />
  )
}

export function TopicPanel({
  client,
  topic,
  onClose,
}: {
  client: SessionAnalysisApi
  topic: Topic | null
  onClose: () => void
}) {
  return (
    <SidePanel
      open={topic !== null}
      onOpenChange={(open) => !open && onClose()}
      title={topic ? topicName(topic) : ''}
      subtitle={topic ? `${fmtN(topic.size)} conversations · ${sources(topic)}` : undefined}
      size="wide"
    >
      {topic && (
        <div className="tw:py-4">
          <TopicMembers client={client} topicId={topic.topic_id} size={topic.size} />
        </div>
      )}
    </SidePanel>
  )
}
