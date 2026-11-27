import { Button, Checkbox, FormGroup, Label, Select, Textarea } from '@keboola/design'
import { useEffect, useId, useMemo, useState } from 'react'
import { FactList, Note, Timestamp, type Fact } from '../../patterns'
import { ProseInline } from '../../patterns/ProseView'
import {
  buildAnswer,
  decisionAnswer,
  decisionOf,
  initialValues,
  taskFields,
  type TaskDecision,
  type TaskField,
  type TaskValue,
} from './taskAnswer'
import type { WorkflowTask } from './types'

function FieldInput({
  field,
  value,
  disabled,
  error,
  attempt,
  onChange,
}: {
  field: TaskField
  value: TaskValue
  disabled: boolean
  error: string | undefined
  attempt: number
  onChange: (next: TaskValue) => void
}) {
  const id = useId()
  const label = field.required ? field.label : `${field.label} (optional)`
  const state = error ? 'error' : undefined
  useEffect(() => {
    if (attempt > 0) document.getElementById(id)?.focus()
  }, [attempt, id])
  if (field.kind === 'boolean' && field.required) {
    return (
      <Checkbox
        checked={value === true}
        disabled={disabled}
        onCheckedChange={(on) => onChange(on === true)}
      >
        {field.label}
      </Checkbox>
    )
  }
  return (
    <FormGroup state={state}>
      <Label htmlFor={id}>{label}</Label>
      {field.kind === 'choice' || field.kind === 'boolean' ? (
        <Select
          id={id}
          items={[
            { value: '', label: field.kind === 'boolean' ? 'Not answered' : 'Choose an answer' },
            ...(field.kind === 'boolean'
              ? [
                  { value: 'yes', label: 'Yes' },
                  { value: 'no', label: 'No' },
                ]
              : field.choices.map((c) => ({ value: c, label: c }))),
          ]}
          value={String(value)}
          disabled={disabled}
          state={state}
          aria-invalid={error ? true : undefined}
          onValueChange={onChange}
        />
      ) : field.kind === 'json' ? (
        <Textarea
          id={id}
          value={String(value)}
          disabled={disabled}
          state={state}
          maxLength={50000}
          aria-invalid={error ? true : undefined}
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
          aria-invalid={error ? true : undefined}
          onValueChange={onChange}
        />
      )}
      {field.hint && <FormGroup.Help>{field.hint}</FormGroup.Help>}
      {error && <FormGroup.Error>{error}</FormGroup.Error>}
    </FormGroup>
  )
}

function DecisionForm({
  decision,
  onAnswer,
  busy,
}: {
  decision: TaskDecision
  onAnswer: (answer: Record<string, unknown>) => void
  busy: boolean
}) {
  const noteId = useId()
  const [note, setNote] = useState('')
  const [chosen, setChosen] = useState<boolean | undefined>()
  const decide = (approved: boolean) => {
    setChosen(approved)
    onAnswer(decisionAnswer(decision, approved, note))
  }
  return (
    <>
      {(decision.kind === 'text' || decision.note) && (
        <FormGroup>
          <Label htmlFor={noteId}>Note (optional)</Label>
          <Textarea
            id={noteId}
            value={note}
            disabled={busy}
            maxLength={10000}
            onValueChange={setNote}
          />
        </FormGroup>
      )}
      <div className="tw:flex tw:gap-2">
        <Button
          type="button"
          variant="primary"
          size="small"
          disabled={busy && chosen !== true}
          isLoading={busy && chosen === true}
          onClick={() => decide(true)}
        >
          Approve
        </Button>
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={busy && chosen !== false}
          isLoading={busy && chosen === false}
          onClick={() => decide(false)}
        >
          Reject
        </Button>
      </div>
    </>
  )
}

export function TaskAnswerForm({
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
  const decision = useMemo(() => decisionOf(task.step, fields), [task.step, fields])
  const [values, setValues] = useState<Record<string, TaskValue>>(() => initialValues(fields))
  const [local, setLocal] = useState<{ field: string; text: string; attempt: number } | undefined>()
  const facts: Fact[] = [
    { label: 'Waits since', value: <Timestamp value={task.created_at} /> },
    { label: 'Expires', value: <Timestamp value={task.expires_at} /> },
    ...(task.test_run ? [{ label: 'Run', value: 'A test run you started' }] : []),
  ]
  const submit = () => {
    const built = buildAnswer(fields, values)
    if ('problem' in built) {
      setLocal((current) => ({
        field: built.field,
        text: built.problem,
        attempt: (current?.attempt ?? 0) + 1,
      }))
      return
    }
    setLocal(undefined)
    onAnswer(built.answer)
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <ProseInline source={task.task} />
      <FactList facts={facts} layout="properties" label="About this task" />
      {decision ? (
        <DecisionForm decision={decision} onAnswer={onAnswer} busy={busy} />
      ) : (
        fields.map((field) => (
          <FieldInput
            key={field.name}
            field={field}
            value={values[field.name] ?? ''}
            disabled={busy}
            error={local?.field === field.name ? local.text : undefined}
            attempt={local?.field === field.name ? local.attempt : 0}
            onChange={(next) => {
              setValues((current) => ({ ...current, [field.name]: next }))
              setLocal((current) => (current?.field === field.name ? undefined : current))
            }}
          />
        ))
      )}
      {problem && (
        <Note tone="warn" heading="The answer was not sent">
          {`${problem} Try again.`}
        </Note>
      )}
      {!decision && (
        <div className="tw:flex tw:gap-2">
          <Button type="button" variant="primary" size="small" isLoading={busy} onClick={submit}>
            Send answer
          </Button>
        </div>
      )}
    </div>
  )
}
