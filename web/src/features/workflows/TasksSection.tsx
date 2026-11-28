import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  CollapsibleList,
  DebouncedSearchInput,
  matchesAllTerms,
  QUICK_FILTER_THRESHOLD,
  LoadFailed,
  Note,
  StateView,
  type CollapsibleListItem,
} from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { workflowsApi } from './api'
import { RUNS_KEY, TASKS_CAP, TASKS_KEY } from './keys'
import { humanise } from './taskAnswer'
import { TaskAnswerForm } from './TaskAnswerForm'
import { useAnswerTask } from './useAnswerTask'
import type { WorkflowShow } from './types'
import { workflowError } from './errors'

const FILTER_MAX = 200

export function TasksSection({ api, show }: { api: ApiClient; show: WorkflowShow }) {
  const client = useMemo(() => workflowsApi(api), [api])
  const id = show.artifact_id
  const [filter, setFilter] = useState('')
  const [capped, setCapped] = useState(false)
  const serverQuery = capped ? filter.trim().slice(0, FILTER_MAX) : ''
  const query = useQuery({
    queryKey: [...TASKS_KEY(id), serverQuery],
    queryFn: () => client.tasks(id, serverQuery),
    retry: false,
    placeholderData: keepPreviousData,
  })
  const { problems, busyTaskId, answer } = useAnswerTask(api, [TASKS_KEY(id), RUNS_KEY(id)])

  useEffect(() => {
    if (query.data && query.data.length >= TASKS_CAP) setCapped(true)
  }, [query.data])

  if (query.isPending) return <StateView state="loading" message="Loading questions…" />
  if (query.isError)
    return <LoadFailed what="the questions" query={query} reason={workflowError(query.error)} />

  const shown = serverQuery
    ? query.data
    : query.data.filter((task) => matchesAllTerms([humanise(task.step), task.task], filter))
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

  if (query.data.length === 0 && filter === '') return null

  return (
    <SectionCard
      id="workflow-tasks"
      title="Questions for you"
      description="Steps of this workflow that wait for your answer. The run continues as soon as you send it."
    >
      {(query.data.length > QUICK_FILTER_THRESHOLD || capped || filter !== '') && (
        <DebouncedSearchInput
          q={filter}
          label="Filter questions"
          placeholder="Filter by step or question"
          onCommit={(next) => setFilter(next.slice(0, FILTER_MAX))}
        />
      )}
      {query.data.length >= TASKS_CAP && (
        <Note tone="neutral" heading={`Showing the first ${TASKS_CAP}`}>
          More questions wait than fit here. Use the filter to find one, or answer these and the
          rest appear.
        </Note>
      )}
      {items.length === 0 ? (
        <StateView state="empty" message="No matching questions." />
      ) : (
        <CollapsibleList label="Questions waiting" items={items} initialCount={50} />
      )}
    </SectionCard>
  )
}
