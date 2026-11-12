import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { workflowsApi } from '../../features/workflows/api'
import { TASK_KEY } from '../../features/workflows/keys'
import { TaskAnswerForm } from '../../features/workflows/TaskAnswerForm'
import { useAnswerTask } from '../../features/workflows/useAnswerTask'
import type { WorkflowTask } from '../../features/workflows/types'
import { DetailPage, Note, StateView } from '../../patterns'

export const Route = createFileRoute('/workflow-tasks/$task_id')({
  component: WorkflowTaskRoute,
})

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
      header={(task) => ({
        eyebrow: 'Workflow question',
        title: task.workflow_title?.trim() || 'Workflow question',
        facts: [{ label: 'Step', value: task.step }],
      })}
      sections={(task) => [
        {
          id: 'question',
          title: 'Your answer',
          body:
            task.state === 'open' ? (
              <TaskAnswerForm
                task={task}
                busy={busyTaskId === task.id}
                problem={problems[task.id] || undefined}
                onAnswer={(body) => answer(task, body)}
              />
            ) : task.state === 'answered' ? (
              <Note tone="neutral" heading="Answered">
                Your answer was sent and the run goes on.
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
      failed={<StateView state="failed" message="Failed to load this question. Try again." />}
      notFound={
        <StateView
          state="not_found"
          message="This question does not exist or was not given to you."
        />
      }
    />
  )
}
