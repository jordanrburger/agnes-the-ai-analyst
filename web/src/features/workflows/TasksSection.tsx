import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { CollapsibleList, Note, StateView, type CollapsibleListItem } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { workflowsApi } from './api'
import { workflowError } from './errors'
import { RUNS_KEY, TASKS_CAP, TASKS_KEY } from './keys'
import { humanise } from './taskAnswer'
import { TaskAnswerForm } from './TaskAnswerForm'
import { useAnswerTask } from './useAnswerTask'
import type { WorkflowShow } from './types'

export function TasksSection({ api, show }: { api: ApiClient; show: WorkflowShow }) {
  const client = useMemo(() => workflowsApi(api), [api])
  const id = show.artifact_id
  const query = useQuery({
    queryKey: TASKS_KEY(id),
    queryFn: () => client.tasks(id),
    retry: false,
  })
  const { problems, busyTaskId, answer } = useAnswerTask(api, [TASKS_KEY(id), RUNS_KEY(id)])

  if (query.isPending) return null
  if (query.isError) return <StateView state="failed" message={workflowError(query.error)} />

  const items: CollapsibleListItem[] = query.data.map((task) => ({
    id: task.id,
    summary: <>{humanise(task.step)}</>,
    detail: (
      <TaskAnswerForm
        task={task}
        busy={busyTaskId === task.id}
        problem={problems[task.id] || undefined}
        onAnswer={(body) => answer(task, body)}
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
