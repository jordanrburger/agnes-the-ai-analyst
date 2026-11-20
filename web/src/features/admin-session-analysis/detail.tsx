import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { errorDetail } from '../../api/errors'
import {
  AppLink,
  CodeBlock,
  CopyValue,
  FactList,
  Note,
  SidePanel,
  StateView,
  Timestamp,
  type Fact,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import type { FacetRow, SessionAnalysisApi } from './api'
import {
  failureLabel,
  humanize,
  placementLabel,
  sentimentLabel,
  signalSourceLabel,
  sourceLabel,
  toolLabel,
} from './format'

type Value = string | number | boolean | null | undefined | string[] | Record<string, number>

function shown(value: Value): ReactNode | null {
  if (value === null || value === undefined || value === '') return null
  if (Array.isArray(value)) return value.length ? value.join(', ') : null
  if (typeof value === 'object') {
    const entries = Object.entries(value)
    return entries.length ? entries.map(([name, count]) => `${name}×${count}`).join(', ') : null
  }
  if (typeof value === 'boolean') return value ? 'yes' : 'no'
  return String(value)
}

function callsByLabel(calls: Record<string, number> | null | undefined): Record<string, number> {
  const labelled: Record<string, number> = {}
  for (const [tool, count] of Object.entries(calls ?? {})) {
    const label = toolLabel(tool)
    labelled[label] = (labelled[label] ?? 0) + count
  }
  return labelled
}

function facts(pairs: [string, Value][]): Fact[] {
  return pairs.flatMap(([label, value]) => {
    const rendered = shown(value)
    return rendered === null ? [] : [{ label, value: rendered }]
  })
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="tw:flex tw:flex-col tw:gap-2">
      <h3 className="tw:m-0 tw:text-sm tw:font-semibold">{title}</h3>
      {children}
    </section>
  )
}

function FactSection({ title, pairs }: { title: string; pairs: [string, Value][] }) {
  const list = facts(pairs)
  if (list.length === 0) return null
  return (
    <Section title={title}>
      <FactList facts={list} />
    </Section>
  )
}

function TimingSection({ pairs }: { pairs: [string, string | null | undefined][] }) {
  const list = pairs.flatMap(([label, value]) =>
    value ? [{ label, value: <Timestamp value={value} /> }] : [],
  )
  if (list.length === 0) return null
  return (
    <Section title="Timing">
      <FactList facts={list} />
    </Section>
  )
}

function Extraction({
  client,
  row,
  onRefreshed,
}: {
  client: SessionAnalysisApi
  row: FacetRow
  onRefreshed: (row: FacetRow) => void
}) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ['admin-session-analysis', 'extraction', row.source, row.thread_id],
    queryFn: () => client.extraction(row.source, row.thread_id),
  })
  const reextract = useMutation({
    mutationFn: () => client.reextract(row.source, row.thread_id),
    onSuccess: (fresh) => {
      toast.success('Re-extracted this conversation.')
      void queryClient.invalidateQueries({ queryKey: ['admin-session-analysis'] })
      if (fresh) onRefreshed(fresh)
    },
    onError: (error) => toast.error(`Could not re-extract: ${errorDetail(error)}`),
  })
  if (query.isPending) return <StateView state="loading" message="Loading the extraction…" />
  if (query.isError)
    return <StateView state="failed" message="Could not load the extraction disclosure." />
  const data = query.data
  if (data.state === 'faithful') {
    return (
      <>
        <Note tone="neutral">
          This transcript is still on record and the prompt version has not changed since this row
          was extracted — what follows is exactly the transcript the model saw.
        </Note>
        <CodeBlock code={data.transcript} label="Transcript the model saw" />
      </>
    )
  }
  if (data.state === 'stale') {
    return (
      <>
        <Note tone="neutral">
          {data.rendered_differently
            ? 'The model was shown this conversation differently when this row was extracted, so today’s version is not what the model saw and no transcript is shown here.'
            : `The extraction prompt has changed since this row was extracted (row: v${data.row.prompt_version ?? '?'}, current: v${data.current_prompt_version}) — showing today’s prompt against yesterday’s facets would misrepresent what produced them, so no transcript is shown here.`}
        </Note>
        <div>
          <Button
            variant="secondary"
            disabled={reextract.isPending}
            onClick={() => reextract.mutate()}
          >
            {reextract.isPending ? 'Re-extracting…' : 'Re-extract now'}
          </Button>
        </div>
      </>
    )
  }
  return (
    <Note tone="neutral">
      The transcript behind this row can no longer be located (file rotated away, or the
      conversation is no longer reachable) — only the stored facets above reflect this conversation.
    </Note>
  )
}

export function ConversationPanel({
  client,
  row,
  onClose,
  onRefreshed,
}: {
  client: SessionAnalysisApi
  row: FacetRow | null
  onClose: () => void
  onRefreshed: (row: FacetRow) => void
}) {
  return (
    <SidePanel
      open={row !== null}
      onOpenChange={(open) => !open && onClose()}
      title={row ? row.task_label || row.thread_id : ''}
      subtitle={row ? `${sourceLabel(row.source)} · ${placementLabel(row)}` : undefined}
    >
      {row && (
        <div className="tw:flex tw:flex-col tw:gap-6 tw:py-4">
          {row.task_summary && (
            <Section title="Summary">
              <p className="tw:m-0">{row.task_summary}</p>
            </Section>
          )}
          <FactSection
            title="Verdict"
            pairs={[
              ['Succeeded', row.task_succeeded],
              [
                'Decided by',
                row.success_signal_source && signalSourceLabel(row.success_signal_source),
              ],
              ['Confidence', row.task_success_confidence],
              ['Failure type', row.failure_type && failureLabel(row.failure_type)],
              ['Failure detail', row.failure_detail],
              ['Technical failure', row.is_technical_failure],
            ]}
          />
          {row.run_end && (
            <FactSection
              title="How the run ended"
              pairs={[
                ['Ended as', row.run_end.end_reason],
                ['Run status', row.run_end.status],
                ['Trigger', row.run_end.trigger_kind],
                ['Compactions', row.run_end.compactions],
                ['Model stopped on', row.run_end.stop_reason],
                ['Cause', row.run_end.local_cause],
                ['Error code', row.run_end.error_code],
                ['Provider status', row.run_end.api_error_status],
              ]}
            />
          )}
          <FactSection
            title="Task"
            pairs={[
              ['Topic', row.topic_name],
              ['Category', placementLabel(row)],
              ['Theme', row.theme_name],
              ['Outcome', row.outcome_type && humanize(row.outcome_type)],
              ['Language', row.conversation_language],
              ['Contains code', row.contains_code],
              ['Improvement', row.improvement_suggestion],
            ]}
          />
          <FactSection
            title="User signals"
            pairs={[
              ['Sentiment', row.user_sentiment && sentimentLabel(row.user_sentiment)],
              ['Satisfaction', row.estimated_satisfaction],
              ['Acknowledged', row.user_acknowledgment],
              ['Follow-up question', row.follow_up_question],
              ['Explicit feedback', row.explicit_feedback],
            ]}
          />
          <FactSection
            title="Shape"
            pairs={[
              ['Turns', row.turn_count],
              ['Messages', row.message_count],
              ['Tool calls', row.tool_call_count],
              ['Tool errors', row.tool_error_count],
              ['Completed', row.conversation_completed],
              ['Abandonment risk', row.abandonment_risk_score],
              ['Last message role', row.last_message_role],
              ['Replied after last tool', row.assistant_responded_after_last_tool],
              ['Final message complete', row.final_assistant_message_complete],
              ['Very short', row.is_very_short_conversation],
              ['Very long', row.is_very_long_conversation],
            ]}
          />
          <FactSection
            title="Tools"
            pairs={[
              ['Used', row.tools_used?.map(toolLabel)],
              ['Calls by name', callsByLabel(row.tool_count_by_name)],
            ]}
          />
          <FactSection
            title="Cost"
            pairs={[
              ['Tokens', row.total_tokens],
              ['Cost (USD)', row.total_cost],
              ['Model', row.model],
              ['Prompt version', row.prompt_version],
            ]}
          />
          <TimingSection
            pairs={[
              ['Started', row.conversation_start],
              ['Ended', row.conversation_end],
              ['Extracted', row.extracted_at],
            ]}
          />
          <Section title="Identity">
            <CopyValue value={`${row.source} / ${row.thread_id}`} label="Conversation id" />
            <AppLink href={`/admin/sessions?q=${encodeURIComponent(row.thread_id)}`}>
              Open the session transcript
            </AppLink>
          </Section>
          <Section title="Extraction">
            <Extraction
              key={`${row.source}/${row.thread_id}/${row.prompt_version}`}
              client={client}
              row={row}
              onRefreshed={onRefreshed}
            />
          </Section>
        </div>
      )}
    </SidePanel>
  )
}
