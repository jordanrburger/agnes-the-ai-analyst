import { useQuery } from '@tanstack/react-query'
import {
  ActivityList,
  CollapsibleList,
  FactList,
  ReadMore,
  StateView,
  Timestamp,
  formatTimestamp,
  type Fact,
} from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import type { ImprovementApi } from './api'
import { checkState, checkText, percent } from './format'
import type { Check, CheckDetail, CheckListParams } from './types'

function AnswerText({
  answer,
  right,
}: {
  answer: string | null | undefined
  right?: boolean | null
}) {
  if (!answer) return null
  return (
    <>
      {right == null ? null : (
        <p>{right ? 'An answer graded right:' : 'An answer graded wrong:'}</p>
      )}
      <ReadMore>
        <ProseBlock source={answer} />
      </ReadMore>
    </>
  )
}

function checkFacts(check: CheckDetail): Fact[] {
  const latest = check.latest
  const wrong = check.must_not_say ?? []
  return [
    { label: 'Question', value: check.question },
    ...(check.expected_answer
      ? [{ label: 'A right answer says', value: check.expected_answer }]
      : []),
    ...(wrong.length > 0 ? [{ label: 'A wrong answer says', value: wrong.join(', ') }] : []),
    { label: 'Verdict', value: latest?.verdict ?? 'Not run yet.' },
    ...(latest?.answers ?? []).map((answer) => ({
      key: `answer-${answer.label}`,
      label: answer.label,
      value: (
        <>
          <p>{answer.outcome}</p>
          <AnswerText answer={answer.answer} right={answer.answer_right} />
        </>
      ),
    })),
  ]
}

function CheckRuns({ client, check }: { client: ImprovementApi; check: Check }) {
  const detail = useQuery({
    queryKey: ['improvement', 'check', check.id],
    queryFn: () => client.check(check.id),
  })
  if (detail.isPending) return <StateView state="loading" message="Loading runs" />
  if (detail.isError)
    return <StateView state="failed" message="Could not load this check's runs." />
  return (
    <>
      <FactList layout="columns" facts={checkFacts(detail.data)} />
      {detail.data.runs.length > 0 && (
        <ActivityList
          label="Runs"
          layout="table"
          columns={['Run', 'Result', 'When']}
          items={detail.data.runs.map((run, index) => ({
            id: `${run.evaluation_id}-${run.arm}-${run.role}-${index}`,
            tone:
              run.attempts === 0 && (run.problems ?? []).length > 0
                ? ('failed' as const)
                : ('ready' as const),
            title: run.label,
            outcome: run.outcome,
            when: formatTimestamp(run.created_at),
          }))}
        />
      )}
    </>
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
  if (checks.data.length === 0) return <StateView state="empty" message="No checks yet." />
  return (
    <CollapsibleList
      label="Checks"
      initialCount={10}
      items={checks.data.map((check) => ({
        id: check.id,
        summary: (
          <>
            <strong>{check.title || check.question}</strong>
            {check.title && check.title !== check.question ? ` — ${check.question}` : null}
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
  const { passed } = state
  return [
    ...(passed ? [] : [{ label: 'Result', value: checkText(state) }]),
    { label: 'Without it', value: percent(evaluation.baseline_rate) },
    { label: 'With it', value: percent(evaluation.candidate_rate) },
    ...(state.detail && !passed ? [{ label: 'Why', value: state.detail }] : []),
    ...(evaluation.finished_at
      ? [{ label: 'Finished', value: <Timestamp value={evaluation.finished_at} /> }]
      : []),
  ]
}
