import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { workflowsApi } from '../../features/workflows/api'
import { workflowPage } from '../../features/workflows/paths'
import { TASK_KEY } from '../../features/workflows/keys'
import {
  OpenRunButton,
  TaskAnswerForm,
  TaskHandedOver,
  TaskMessage,
} from '../../features/workflows/TaskAnswerForm'
import { answerRows, personDecisionAnswer } from '../../features/workflows/taskAnswer'
import { useAnswerTask } from '../../features/workflows/useAnswerTask'
import type { WorkflowTask } from '../../features/workflows/types'
import { AppLink, DetailPage, LoadFailed, Note, StateView } from '../../patterns'

export const Route = createFileRoute('/workflow-tasks/$task_id')({
  component: WorkflowTaskRoute,
})

function givenAnswer(answer: WorkflowTask['answer']): string | null {
  if (!answer) return null
  const decision = personDecisionAnswer(answer)
  if (decision) return decision.note ? `${decision.verdict}: ${decision.note}` : decision.verdict
  const rows = answerRows(answer)
  return rows ? rows.map((row) => `${row.label}: ${row.value}`).join(' · ') : null
}

function WorkflowTaskRoute() {
  const { task_id: id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => workflowsApi(api), [api])
  const query = useQuery({ queryKey: TASK_KEY(id), queryFn: () => client.task(id), retry: false })
  const { problems, busyTaskId, answer } = useAnswerTask(api, [TASK_KEY(id)])

  useEffect(() => {
    document.title = `Workflow question — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage<WorkflowTask>
      query={query}
      header={(task) => {
        const message = task.state === 'delivered'
        const kind = message ? 'Workflow message' : 'Workflow question'
        const workflow = task.workflow_title?.trim() || null
        const step = task.step_title?.trim() || null
        return {
          eyebrow: kind,
          title: `${step ?? workflow ?? kind}${task.test_run ? ' (test run)' : ''}`,
          subtitle: (
            <>
              {'In the workflow '}
              {task.artifact_id ? (
                <AppLink href={workflowPage(task.artifact_id)}>
                  {workflow ?? 'Untitled workflow'}
                </AppLink>
              ) : (
                (workflow ?? 'Untitled workflow')
              )}
            </>
          ),
          facts: step ? [] : [{ label: 'Step', value: task.step }],
          secondaryAction: task.run_url ? <OpenRunButton href={task.run_url} /> : undefined,
        }
      }}
      sections={(task) => [
        {
          id: 'question',
          title:
            task.state === 'delivered'
              ? 'Message'
              : task.state === 'open' && !task.can_answer
                ? 'Question'
                : 'Your answer',
          body:
            task.state === 'delivered' ? (
              <TaskMessage task={task} />
            ) : task.state === 'open' && !task.can_answer ? (
              <TaskHandedOver task={task} />
            ) : task.state === 'open' ? (
              <TaskAnswerForm
                task={task}
                busy={busyTaskId === task.id}
                problem={problems[task.id] || undefined}
                final={task.final_step}
                onAnswer={(body) => answer(task, body)}
              />
            ) : task.state === 'answered' ? (
              <Note tone="neutral" heading="Answered">
                {givenAnswer(task.answer)
                  ? `${task.escalation ? 'The answer was' : 'You answered'}: ${givenAnswer(task.answer)}. `
                  : ''}
                {task.escalation
                  ? task.final_step
                    ? 'The question was answered and it ended the run.'
                    : 'The question was answered and the run goes on.'
                  : task.final_step
                    ? 'Your answer was sent and it ended the run.'
                    : 'Your answer was sent and the run goes on.'}
              </Note>
            ) : task.state === 'expired' ? (
              <Note tone="warn" heading="This question expired">
                Nobody answered in time, so the step failed. Ask the workflow's owner to run it
                again if it is still needed.
              </Note>
            ) : (
              <Note tone="warn" heading="This question was cancelled">
                The run was cancelled or the workflow was handed to a new owner before you answered.
                Nothing more is needed from you.
              </Note>
            ),
        },
      ]}
      loading="Loading question…"
      failed={<LoadFailed what="this question" query={query} />}
      notFound={
        <StateView
          state="not_found"
          message="This question does not exist or was not given to you."
        />
      }
    />
  )
}
