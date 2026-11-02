import { useQuery } from '@tanstack/react-query'
import {
  ActivityList,
  CollapsibleList,
  FactList,
  ReadMore,
  StateView,
  StatusMark,
  Timestamp,
  formatTimestamp,
  type Fact,
} from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import type { ImprovementApi } from './api'
import { checkState } from './check-state'
import { CheckResult } from './CheckResult'
import type { Check, CheckDetail, CheckListParams, Verification } from './types'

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
  const latest = detail.data.latest?.evaluation_id
  const earlier = detail.data.runs.filter((run) => run.evaluation_id !== latest)
  return (
    <>
      <FactList layout="columns" facts={checkFacts(detail.data)} />
      {earlier.length > 0 && (
        <ActivityList
          label="Earlier runs"
          layout="table"
          columns={['Run', 'Result', 'When']}
          items={earlier.map((run, index) => ({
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
  emptyText,
  worse = [],
}: {
  client: ImprovementApi
  params: CheckListParams
  emptyText?: string
  worse?: readonly string[]
}) {
  const checks = useQuery({
    queryKey: ['improvement', 'checks', params],
    queryFn: () => client.checks(params),
  })
  if (checks.isPending) return <StateView state="loading" message="Loading checks" />
  if (checks.isError) return <StateView state="failed" message="Could not load the checks." />
  if (checks.data.length === 0)
    return emptyText ? <StateView state="empty" message={emptyText} /> : null
  return (
    <CollapsibleList
      label="Checks"
      initialCount={10}
      items={[...checks.data]
        .sort((a, b) => Number(worse.includes(b.id)) - Number(worse.includes(a.id)))
        .map((check) => ({
          id: check.id,
          defaultOpen: worse.includes(check.id),
          summary: (
            <>
              {worse.includes(check.id) && <StatusMark tone="failed" label="Got worse" />}{' '}
              <strong>{check.title || check.question}</strong>
              {check.title && check.title !== check.question ? ` — ${check.question}` : null}
            </>
          ),
          detail: <CheckRuns client={client} check={check} />,
        }))}
    />
  )
}

const rightCount = (passes: number, attempts: number): string => `${passes} of ${attempts}`

const rightAnswers = ({
  baseline_passes,
  baseline_attempts,
  candidate_passes,
  candidate_attempts,
}: Verification): Fact[] =>
  baseline_passes != null && candidate_passes != null && baseline_attempts && candidate_attempts
    ? [
        {
          label: 'Right answers',
          value: `${rightCount(baseline_passes, baseline_attempts)} without it → ${rightCount(candidate_passes, candidate_attempts)} with it`,
        },
      ]
    : []

const finishedArms = ({ baseline_rate, candidate_rate }: Verification): string => {
  if (baseline_rate != null && candidate_rate != null) return 'the remaining runs were not run'
  if (baseline_rate != null) return 'only the runs without it finished'
  if (candidate_rate != null) return 'only the runs with it finished'
  return 'neither the runs without it nor the runs with it finished'
}

const stoppedEarly = (verification: Verification): Fact[] =>
  verification.stopped_early
    ? [
        {
          label: 'Stopped early',
          value: `Stopped once the proposal could no longer pass; ${finishedArms(verification)}`,
        },
      ]
    : []

export const evaluationFacts = (status: string, verification: Verification): Fact[] => [
  {
    label: 'Result',
    value: (
      <CheckResult
        state={checkState({ status, target_kind: 'memory', evaluation: verification })}
        verification={verification}
      />
    ),
  },
  ...rightAnswers(verification),
  ...stoppedEarly(verification),
  ...(verification.finished_at
    ? [{ label: 'Finished', value: <Timestamp value={verification.finished_at} /> }]
    : []),
]
