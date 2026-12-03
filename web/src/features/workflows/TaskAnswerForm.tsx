import { Button, ButtonInline, Checkbox, FormGroup, Label, Select, Textarea } from '@keboola/design'
import { useEffect, useId, useMemo, useState } from 'react'
import { FactList, Note, ReadMore, Timestamp, type Fact } from '../../patterns'
import { ProseInline } from '../../patterns/ProseView'
import {
  buildAnswer,
  choiceLabels,
  decisionAnswer,
  decisionOf,
  initialValues,
  takesNote,
  taskFields,
  taskPartsOf,
  withLineBreaks,
  type TaskDecision,
  type TaskField,
  type TaskPart,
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
  const [noting, setNoting] = useState(false)
  const [chosen, setChosen] = useState<boolean | string | undefined>()
  const decide = (value: boolean | string) => {
    setChosen(value)
    onAnswer(decisionAnswer(decision, value, note))
  }
  const labels = choiceLabels(decision.choices)
  const options: { value: boolean | string; label: string }[] =
    decision.kind !== 'choice'
      ? [
          { value: true, label: 'Approve' },
          { value: false, label: 'Reject' },
        ]
      : decision.choices.map((choice, index) => ({ value: choice, label: labels[index] ?? choice }))
  return (
    <>
      {takesNote(decision) && noting && (
        <FormGroup>
          <Label htmlFor={noteId}>Note (optional)</Label>
          <Textarea
            id={noteId}
            value={note}
            disabled={busy}
            maxLength={10000}
            autoFocus
            onValueChange={setNote}
          />
        </FormGroup>
      )}
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        {options.map((option, index) => (
          <Button
            key={String(option.value)}
            type="button"
            variant={index === 0 ? 'primary' : 'secondary'}
            size="small"
            disabled={busy && chosen !== option.value}
            isLoading={busy && chosen === option.value}
            onClick={() => decide(option.value)}
          >
            {option.label}
          </Button>
        ))}
        {takesNote(decision) && !noting && (
          <ButtonInline color="muted" disabled={busy} onClick={() => setNoting(true)}>
            Add a note
          </ButtonInline>
        )}
      </div>
    </>
  )
}

const SHORT_VALUE_CHARS = 80

function isShort(value: string): boolean {
  return !value.includes('\n') && value.length <= SHORT_VALUE_CHARS
}

function PartValue({ value, crowded }: { value: string; crowded: boolean }) {
  const body = <ProseInline source={withLineBreaks(value)} />
  if (isShort(value)) return body
  const lines = value.includes('\n') ? 5 : crowded ? 2 : 3
  return <ReadMore lines={lines}>{body}</ReadMore>
}

function TaskText({ source }: { source: string }) {
  return (
    <ReadMore lines={8}>
      <ProseInline source={withLineBreaks(source)} />
    </ReadMore>
  )
}

type PartGroup =
  | { kind: 'text'; text: string }
  | { kind: 'values'; parts: { label: string; value: string; key: string }[] }

function groupParts(parts: TaskPart[]): PartGroup[] {
  const groups: PartGroup[] = []
  parts.forEach((part, index) => {
    if ('text' in part) {
      groups.push({ kind: 'text', text: part.text })
      return
    }
    const item = { label: part.label, value: part.value, key: `${index}` }
    const last = groups.at(-1)
    if (last?.kind === 'values') last.parts.push(item)
    else groups.push({ kind: 'values', parts: [item] })
  })
  return groups
}

function TaskQuestion({ task }: { task: WorkflowTask }) {
  const parts = taskPartsOf(task.task_parts)
  if (!parts) return <TaskText source={task.task} />
  return (
    <>
      {groupParts(parts).map((group, index) =>
        group.kind === 'text' ? (
          <TaskText key={index} source={group.text} />
        ) : (
          <FactList
            key={index}
            facts={group.parts.map((part): Fact => ({
              key: part.key,
              label: part.label,
              value: <PartValue value={part.value} crowded={group.parts.length > 2} />,
            }))}
            layout={group.parts.every((part) => isShort(part.value)) ? 'properties' : 'stacked'}
            label="What this question is about"
          />
        ),
      )}
    </>
  )
}

function WaitLine({ task }: { task: WorkflowTask }) {
  return (
    <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
      Asked <Timestamp value={task.created_at} /> · expires <Timestamp value={task.expires_at} />
      {task.test_run ? ' · a test run you started' : ''}
    </p>
  )
}

function EscalationNote({ task }: { task: WorkflowTask }) {
  const escalation = task.escalation
  if (!escalation) return null
  const handedOver = escalation.mode === 'hand_over'
  const asked = <Timestamp value={task.created_at} focusable={false} />
  if (escalation.yours) {
    return (
      <Note tone="neutral" heading="Escalated to you">
        {escalation.first_person} was asked first ({asked}) and has not answered.{' '}
        {handedOver
          ? 'Only you can answer now.'
          : 'Either of you can answer; the first answer counts.'}
      </Note>
    )
  }
  return (
    <Note tone="neutral" heading={handedOver ? 'Handed over' : 'Escalated'}>
      You were asked first ({asked}) and the question went on to {escalation.second_person}
      {escalation.escalated_at ? (
        <>
          {' ('}
          <Timestamp value={escalation.escalated_at} focusable={false} />)
        </>
      ) : null}
      .{' '}
      {handedOver
        ? 'Only they can answer now; nothing more is needed from you.'
        : 'Either of you can answer; the first answer counts.'}
    </Note>
  )
}

export function TaskHandedOver({ task }: { task: WorkflowTask }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <EscalationNote task={task} />
      <TaskQuestion task={task} />
    </div>
  )
}

export function TaskMessage({ task }: { task: WorkflowTask }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <TaskQuestion task={task} />
      <Note tone="neutral" heading="No answer is needed">
        The workflow sent you this message and went on.
      </Note>
    </div>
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
  const decision = useMemo(() => decisionOf(fields, task.step), [fields, task.step])
  const [values, setValues] = useState<Record<string, TaskValue>>(() => initialValues(fields))
  const [local, setLocal] = useState<{ field: string; text: string; attempt: number } | undefined>()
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
      <EscalationNote task={task} />
      <TaskQuestion task={task} />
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
      <WaitLine task={task} />
    </div>
  )
}
