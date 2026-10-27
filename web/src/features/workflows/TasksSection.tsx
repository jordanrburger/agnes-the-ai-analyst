import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { CollapsibleList, Note, StateView, type CollapsibleListItem } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { workflowError } from './errors'
import { RUNS_KEY, TASKS_CAP, TASKS_KEY } from './keys'
import { TaskAnswerForm } from './TaskAnswerForm'
import type { WorkflowShow, WorkflowTask } from './types'

export function TasksSection({ api, show }: { api: ApiClient; show: WorkflowShow }) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const id = show.artifact_id
  const [problems, setProblems] = useState<Record<string, string>>({})
  const query = useQuery({
    queryKey: TASKS_KEY(id),
    queryFn: () => client.tasks(id),
    retry: false,
  })
  const answer = useMutation({
    mutationFn: ({ task, body }: { task: WorkflowTask; body: Record<string, unknown> }) =>
      client.answerTask(task.id, body),
    onSuccess: async (_result, { task }) => {
      setProblems((current) => ({ ...current, [task.id]: '' }))
      toast.success('Answer sent')
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: TASKS_KEY(id) }),
        queryClient.invalidateQueries({ queryKey: RUNS_KEY(id) }),
      ])
    },
    onError: async (error: unknown, { task }) => {
      setProblems((current) => ({ ...current, [task.id]: workflowError(error) }))
      await queryClient.invalidateQueries({ queryKey: TASKS_KEY(id) })
    },
  })

  if (query.isPending) return null
  if (query.isError) return <StateView state="failed" message={workflowError(query.error)} />

  const items: CollapsibleListItem[] = query.data.map((task) => ({
    id: task.id,
    summary: <>{task.step}</>,
    detail: (
      <TaskAnswerForm
        task={task}
        busy={answer.isPending && answer.variables?.task.id === task.id}
        problem={problems[task.id] || undefined}
        onAnswer={(body) => answer.mutate({ task, body })}
      />
    ),
    defaultOpen: true,
  }))

  if (items.length === 0) return null

  return (
    <SectionCard
      id="workflow-tasks"
      title="Questions for you"
      description="Steps of this workflow that wait for your answer. The run continues as soon as you send it."
    >
      {items.length >= TASKS_CAP && (
        <Note tone="neutral" heading={`Showing the first ${TASKS_CAP}`}>
          More questions wait than fit here. Answer these and the rest appear.
        </Note>
      )}
      <CollapsibleList label="Questions waiting" items={items} initialCount={50} />
    </SectionCard>
  )
}
