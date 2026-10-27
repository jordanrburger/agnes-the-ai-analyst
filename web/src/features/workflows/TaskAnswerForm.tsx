import { Button, Checkbox, FormGroup, Label, Select, Textarea } from '@keboola/design'
import { useId, useMemo, useState } from 'react'
import { FactList, Note, Timestamp, type Fact } from '../../patterns'
import {
  buildAnswer,
  initialValues,
  taskFields,
  type TaskField,
  type TaskValue,
} from './taskAnswer'
import type { WorkflowTask } from './types'

function FieldInput({
  field,
  value,
  disabled,
  error,
  onChange,
}: {
  field: TaskField
  value: TaskValue
  disabled: boolean
  error: string | undefined
  onChange: (next: TaskValue) => void
}) {
  const id = useId()
  const label = field.required ? field.label : `${field.label} (optional)`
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
    <FormGroup>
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
          aria-invalid={error ? true : undefined}
          onValueChange={onChange}
        />
      ) : field.kind === 'json' ? (
        <Textarea
          id={id}
          value={String(value)}
          disabled={disabled}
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
  const [values, setValues] = useState<Record<string, TaskValue>>(() => initialValues(fields))
  const [local, setLocal] = useState<{ field: string; text: string } | undefined>()
  const facts: Fact[] = [
    { label: 'Waits since', value: <Timestamp value={task.created_at} /> },
    { label: 'Expires', value: <Timestamp value={task.expires_at} /> },
    ...(task.test_run ? [{ label: 'Run', value: 'A test run you started' }] : []),
  ]
  const submit = () => {
    const built = buildAnswer(fields, values)
    if ('problem' in built) {
      setLocal({ field: built.field, text: built.problem })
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
          error={local?.field === field.name ? local.text : undefined}
          onChange={(next) => setValues((current) => ({ ...current, [field.name]: next }))}
        />
      ))}
      {problem && (
        <Note tone="warn" heading="The answer was not sent">
          {`${problem} Try again.`}
        </Note>
      )}
      <div className="tw:flex tw:gap-2">
        <Button type="button" variant="primary" size="small" isLoading={busy} onClick={submit}>
          Send answer
        </Button>
      </div>
    </div>
  )
}
