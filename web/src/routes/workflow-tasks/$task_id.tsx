import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { workflowsApi } from '../../features/workflows/api'
import { workflowError } from '../../features/workflows/errors'
import { TASK_KEY } from '../../features/workflows/keys'
import { TaskAnswerForm } from '../../features/workflows/TaskAnswerForm'
import type { WorkflowTask } from '../../features/workflows/types'
import { DetailPage, Note, StateView } from '../../patterns'
import { toast } from '../../patterns/toast'

export const Route = createFileRoute('/workflow-tasks/$task_id')({
  component: WorkflowTaskRoute,
})

function WorkflowTaskRoute() {
  const { task_id: id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const [problem, setProblem] = useState<string | undefined>()
  const query = useQuery({ queryKey: TASK_KEY(id), queryFn: () => client.task(id), retry: false })
  const answer = useMutation({
    mutationFn: (body: Record<string, unknown>) => client.answerTask(id, body),
    onSuccess: async () => {
      setProblem(undefined)
      toast.success('Answer sent')
      await queryClient.invalidateQueries({ queryKey: TASK_KEY(id) })
    },
    onError: async (error: unknown) => {
      setProblem(workflowError(error))
      await queryClient.invalidateQueries({ queryKey: TASK_KEY(id) })
    },
  })

  useEffect(() => {
    document.title = `Workflow question — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage<WorkflowTask>
      query={query}
      header={(task) => ({
        eyebrow: 'Workflow question',
        title: task.workflow_title?.trim() || task.step,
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
                busy={answer.isPending}
                problem={problem}
                onAnswer={(body) => answer.mutate(body)}
              />
            ) : task.state === 'answered' ? (
              <Note tone="neutral" heading="Answered">
                Your answer was sent and the run goes on.
              </Note>
            ) : (
              <Note tone="warn" heading="This question is closed">
                It expired or the run was cancelled before it was answered. Nothing more is needed
                from you.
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
