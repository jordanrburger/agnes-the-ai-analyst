import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink, Note, StateView } from '../../patterns'
import { ApprovalDetail } from './ApprovalDecision'
import { workflowsApi } from './api'
import { APPROVALS_KEY, TASKS_KEY } from './keys'
import type { StepTitles } from './present'
import { TaskAnswerForm } from './TaskAnswerForm'
import type { RunStep, StepWait, WorkflowApproval, WorkflowTask } from './types'
import type { Choice } from './useApprovalDecision'

const POLL_MS = 4000

export function waitRef(step: RunStep): string | null {
  const wait = step.waits_for
  const detail = step.decision?.detail
  if (!wait || !detail || typeof detail !== 'object') return null
  const fields = detail as Record<string, unknown>
  const ref = wait.kind === 'question' ? fields.task_id : fields.approval_id
  return typeof ref === 'string' && ref ? ref : null
}

export interface ViewerWait {
  task?: WorkflowTask
  approval?: WorkflowApproval
  loading: boolean
}

function ownRef(step: RunStep, runId: string | undefined): string | null {
  return step.waits_for?.you && step.run_id === runId ? waitRef(step) : null
}

function refsOf(
  steps: readonly RunStep[],
  runId: string | undefined,
  kind: StepWait['kind'],
): string[] {
  return steps.flatMap((step) => {
    const ref = step.waits_for?.kind === kind ? ownRef(step, runId) : null
    return ref ? [ref] : []
  })
}

function pollWhileMissing(refs: readonly string[]) {
  return (query: { state: { status: string; data?: readonly { id: string }[] } }) => {
    if (query.state.status === 'error') return false
    const have = new Set((query.state.data ?? []).map((item) => item.id))
    return refs.some((ref) => !have.has(ref)) ? POLL_MS : false
  }
}

export function useViewerWaits(
  api: ApiClient,
  id: string,
  runId: string | undefined,
  steps: readonly RunStep[],
) {
  const client = useMemo(() => workflowsApi(api), [api])
  const questions = refsOf(steps, runId, 'question')
  const approvals = refsOf(steps, runId, 'approval')
  const tasks = useQuery({
    queryKey: [...TASKS_KEY(id), ''],
    queryFn: () => client.tasks(id, ''),
    retry: false,
    enabled: questions.length > 0,
    refetchInterval: pollWhileMissing(questions),
  })
  const decisions = useQuery({
    queryKey: APPROVALS_KEY(id),
    queryFn: () => client.approvals(id),
    retry: false,
    enabled: approvals.length > 0,
    refetchInterval: pollWhileMissing(approvals),
  })
  return (step: RunStep): ViewerWait => {
    const ref = ownRef(step, runId)
    if (ref === null) return { loading: false }
    if (step.waits_for?.kind === 'question') {
      return { task: tasks.data?.find((task) => task.id === ref), loading: tasks.isPending }
    }
    return {
      approval: decisions.data?.find((approval) => approval.id === ref),
      loading: decisions.isPending,
    }
  }
}

export function waitHeading(wait: StepWait): string {
  if (wait.you)
    return wait.kind === 'question' ? 'Waits for your answer' : 'Waits for your approval'
  if (wait.who === 'agent') {
    return wait.name
      ? `Waits for the approving agent ${wait.name}`
      : 'Waits for the approving agent'
  }
  const name = wait.name ?? 'someone else'
  if (wait.kind === 'question') return `Waits for an answer from ${name}`
  if (wait.who === 'owner') return `Waits for ${name} or a deputy to approve`
  return `Waits for ${name} to approve`
}

function waitBody(wait: StepWait): string {
  if (wait.who === 'agent') return 'Nothing is sent unless the agent allows it.'
  if (wait.kind === 'question' && wait.either)
    return 'Either of them can answer it; the first answer counts. The run goes on once one of them does.'
  if (wait.kind === 'question') return 'Only they can answer it. The run goes on once they do.'
  return 'Only they can approve or reject it. Nothing is sent until then.'
}

export function StepWaits({
  wait,
  waitId,
  found: { task, approval, loading },
  sent,
  answering,
  problem,
  titles,
  showButtons = true,
  buttonsFirst = false,
  final = false,
  onAnswer,
  onDecide,
}: {
  wait: StepWait
  waitId: string | null
  found: ViewerWait
  sent: boolean
  answering: boolean
  problem: string | undefined
  titles: StepTitles
  showButtons?: boolean
  buttonsFirst?: boolean
  final?: boolean
  onAnswer: (task: WorkflowTask, answer: Record<string, unknown>) => void
  onDecide: (choice: Choice) => void
}) {
  if (wait.you && task) {
    return (
      <TaskAnswerForm
        key={task.id}
        task={task}
        busy={answering}
        problem={problem}
        answerFirst={buttonsFirst}
        final={final}
        onAnswer={(answer) => onAnswer(task, answer)}
      />
    )
  }
  if (wait.you && approval) {
    if (approval.approver_unavailable) return null
    return (
      <ApprovalDetail
        approval={approval}
        onDecide={onDecide}
        titles={titles}
        showButtons={showButtons}
        buttonsFirst={buttonsFirst}
      />
    )
  }
  if (wait.you && sent) {
    return (
      <Note tone="neutral" heading={wait.kind === 'question' ? 'Answer sent' : 'Decision sent'}>
        The run picks it up in a moment.
      </Note>
    )
  }
  if (wait.you && loading) {
    return <StateView state="loading" message="Loading what waits for you…" />
  }
  const page = wait.kind === 'question' ? 'workflow-tasks' : 'workflow-approvals'
  return (
    <Note tone="neutral" heading={waitHeading(wait)}>
      {wait.you && waitId ? (
        <AppLink href={`/${page}/${encodeURIComponent(waitId)}`}>
          {wait.kind === 'question' ? 'Answer it on its own page' : 'Decide on its own page'}
        </AppLink>
      ) : (
        waitBody(wait)
      )}
    </Note>
  )
}
