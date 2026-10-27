import { Button, Checkbox, FormGroup, Label, Select, Textarea } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  CollapsibleList,
  FactList,
  Note,
  StateView,
  Timestamp,
  type CollapsibleListItem,
  type Fact,
} from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { workflowError } from './errors'
import { APPROVALS_CAP, RUNS_KEY, TASKS_KEY } from './keys'
import {
  buildAnswer,
  initialValues,
  taskFields,
  type TaskField,
  type TaskValue,
} from './taskAnswer'
import type { WorkflowShow, WorkflowTask } from './types'

function FieldInput({
  field,
  value,
  disabled,
  onChange,
}: {
  field: TaskField
  value: TaskValue
  disabled: boolean
  onChange: (next: TaskValue) => void
}) {
  const id = useId()
  const label = field.required ? field.name : `${field.name} (optional)`
  if (field.kind === 'boolean') {
    return (
      <Checkbox
        checked={value === true}
        disabled={disabled}
        onCheckedChange={(on) => onChange(on === true)}
      >
        {field.name}
      </Checkbox>
    )
  }
  return (
    <FormGroup>
      <Label htmlFor={id}>{label}</Label>
      {field.kind === 'choice' ? (
        <Select
          id={id}
          items={[
            { value: '', label: 'Choose…' },
            ...field.choices.map((c) => ({ value: c, label: c })),
          ]}
          value={String(value)}
          disabled={disabled}
          onValueChange={onChange}
        />
      ) : field.kind === 'json' ? (
        <Textarea
          id={id}
          value={String(value)}
          disabled={disabled}
          maxLength={50000}
          onValueChange={onChange}
        />
      ) : (
        <FormGroup.TextInput
          id={id}
          autoComplete="off"
          inputMode={field.kind === 'text' ? undefined : 'decimal'}
          value={String(value)}
          disabled={disabled}
          maxLength={10000}
          onValueChange={onChange}
        />
      )}
    </FormGroup>
  )
}

function TaskDetail({
  task,
  onAnswer,
  busy,
  problem,
}: {
  task: WorkflowTask
  onAnswer: (answer: Record<string, unknown>) => void
  busy: boolean
  problem: string | undefined
}) {
  const fields = useMemo(() => taskFields(task.answer_schema), [task.answer_schema])
  const [values, setValues] = useState<Record<string, TaskValue>>(() => initialValues(fields))
  const [local, setLocal] = useState<string | undefined>()
  const facts: Fact[] = [
    { label: 'Waits since', value: <Timestamp value={task.created_at} /> },
    { label: 'Expires', value: <Timestamp value={task.expires_at} /> },
    ...(task.test_run ? [{ label: 'Run', value: 'A test run you started' }] : []),
  ]
  const submit = () => {
    const built = buildAnswer(fields, values)
    if ('problem' in built) {
      setLocal(built.problem)
      return
    }
    setLocal(undefined)
    onAnswer(built.answer)
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <p className="tw:m-0 tw:whitespace-pre-wrap">{task.task}</p>
      <FactList facts={facts} layout="properties" label="About this task" />
      {fields.map((field) => (
        <FieldInput
          key={field.name}
          field={field}
          value={values[field.name] ?? ''}
          disabled={busy}
          onChange={(next) => setValues((current) => ({ ...current, [field.name]: next }))}
        />
      ))}
      {(local ?? problem) && (
        <Note tone="warn" heading="The answer was not sent">
          {local ?? problem}
        </Note>
      )}
      <div className="tw:flex tw:gap-2">
        <Button type="button" variant="primary" size="small" disabled={busy} onClick={submit}>
          {busy ? 'Sending…' : 'Send answer'}
        </Button>
      </div>
    </div>
  )
}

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
      <TaskDetail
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
      {items.length >= APPROVALS_CAP && (
        <Note tone="neutral" heading={`Showing the first ${APPROVALS_CAP}`}>
          More questions wait than fit here. Answer these and the rest appear.
        </Note>
      )}
      <CollapsibleList label="Questions waiting" items={items} initialCount={50} />
    </SectionCard>
  )
}
