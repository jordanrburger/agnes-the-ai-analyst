import { useQuery } from '@tanstack/react-query'
import { CollapsibleList, FactList, StateView, Timestamp, formatTimestamp } from '../../patterns'
import type { ImprovementApi } from './api'
import { checkState, checkText, percent } from './format'
import type { Check, CheckListParams } from './types'

function expectationText(expectations: Record<string, unknown>): string {
  return Object.entries(expectations)
    .map(([key, value]) => `${key}: ${Array.isArray(value) ? value.join(', ') : String(value)}`)
    .join('; ')
}

function CheckRuns({ client, check }: { client: ImprovementApi; check: Check }) {
  const detail = useQuery({
    queryKey: ['improvement', 'check', check.id],
    queryFn: () => client.check(check.id),
  })
  if (detail.isPending) return <StateView state="loading" message="Loading runs" />
  if (detail.isError)
    return <StateView state="failed" message="Could not load this check's runs." />
  if (detail.data.runs.length === 0) return <p>Not run yet.</p>
  return (
    <FactList
      facts={detail.data.runs.map((run, index) => ({
        key: `${run.evaluation_id}-${run.arm}-${run.role}-${index}`,
        label: `${run.arm} · ${run.role}`,
        value: `${run.verdict ?? 'open'}, ${run.passes} of ${run.attempts} passed · ${formatTimestamp(run.created_at)}`,
      }))}
    />
  )
}

export function ChecksList({
  client,
  params,
}: {
  client: ImprovementApi
  params: CheckListParams
}) {
  const checks = useQuery({
    queryKey: ['improvement', 'checks', params],
    queryFn: () => client.checks(params),
  })
  if (checks.isPending) return <StateView state="loading" message="Loading checks" />
  if (checks.isError) return <StateView state="failed" message="Could not load the checks." />
  if (checks.data.length === 0) return <p>No checks yet.</p>
  return (
    <CollapsibleList
      label="Checks"
      initialCount={10}
      items={checks.data.map((check) => ({
        id: check.id,
        summary: (
          <>
            <strong>{check.title || check.question}</strong> — {check.question}
            {Object.keys(check.expectations).length > 0 && (
              <> ({expectationText(check.expectations)})</>
            )}
          </>
        ),
        detail: <CheckRuns client={client} check={check} />,
      }))}
    />
  )
}

export function evaluationFacts(
  status: string,
  evaluation: {
    status: string
    reason?: string | null
    baseline_rate?: number | null
    candidate_rate?: number | null
    finished_at?: string | null
  },
) {
  const state = checkState({ status, evaluation })
  return [
    { label: 'Result', value: checkText(state) },
    { label: 'Without it', value: percent(evaluation.baseline_rate) },
    { label: 'With it', value: percent(evaluation.candidate_rate) },
    ...(state.detail ? [{ label: 'Why', value: state.detail }] : []),
    ...(evaluation.finished_at
      ? [{ label: 'Finished', value: <Timestamp value={evaluation.finished_at} /> }]
      : []),
  ]
}
