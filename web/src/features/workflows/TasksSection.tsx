import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  CollapsibleList,
  DebouncedSearchInput,
  Note,
  StateView,
  type CollapsibleListItem,
} from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { workflowsApi } from './api'
import { workflowError } from './errors'
import { RUNS_KEY, TASKS_CAP, TASKS_KEY } from './keys'
import { humanise } from './taskAnswer'
import { TaskAnswerForm } from './TaskAnswerForm'
import { useAnswerTask } from './useAnswerTask'
import type { WorkflowShow } from './types'

const QUICK_FILTER_FROM = 6

export function TasksSection({ api, show }: { api: ApiClient; show: WorkflowShow }) {
  const client = useMemo(() => workflowsApi(api), [api])
  const id = show.artifact_id
  const query = useQuery({
    queryKey: TASKS_KEY(id),
    queryFn: () => client.tasks(id),
    retry: false,
  })
  const [filter, setFilter] = useState('')
  const { problems, busyTaskId, answer } = useAnswerTask(api, [TASKS_KEY(id), RUNS_KEY(id)])

  if (query.isPending) return null
  if (query.isError) return <StateView state="failed" message={workflowError(query.error)} />

  const needle = filter.trim().toLowerCase()
  const shown = needle
    ? query.data.filter((task) =>
        `${humanise(task.step)} ${task.task}`.toLowerCase().includes(needle),
      )
    : query.data
  const items: CollapsibleListItem[] = shown.map((task) => ({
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

  if (query.data.length === 0) return null

  return (
    <SectionCard
      id="workflow-tasks"
      title="Questions for you"
      description="Steps of this workflow that wait for your answer. The run continues as soon as you send it."
    >
      {query.data.length > QUICK_FILTER_FROM && (
        <DebouncedSearchInput
          q={filter}
          label="Filter questions"
          placeholder="Filter by step or question"
          onCommit={setFilter}
        />
      )}
      {query.data.length >= TASKS_CAP && (
        <Note tone="neutral" heading={`Showing the first ${TASKS_CAP}`}>
          More questions wait than fit here. Answer these and the rest appear.
        </Note>
      )}
      {items.length === 0 ? (
        <StateView state="empty" message="No question matches this filter." />
      ) : (
        <CollapsibleList label="Questions waiting" items={items} initialCount={50} />
      )}
    </SectionCard>
  )
}
