import { Button, ButtonInline, Checkbox, FormGroup, Label, Select, Textarea } from '@keboola/design'
import { useEffect, useId, useMemo, useState } from 'react'
import { AppLink, FactList, Note, ReadMore, Timestamp, type Fact } from '../../patterns'
import { ProseInline } from '../../patterns/ProseView'
import {
  buildAnswer,
  choiceLabels,
  decisionAnswer,
  decisionOf,
  firstMissing,
  missingText,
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

function noteLabelOf(decision: TaskDecision): string {
  const own = decision.noteLabel?.trim() || 'Note'
  return decision.noteRequired ? own : `${own} (optional)`
}

function DecisionForm({
  decision,
  onAnswer,
  busy,
  final,
}: {
  decision: TaskDecision
  onAnswer: (answer: Record<string, unknown>) => void
  busy: boolean
  final: boolean
}) {
  const noteId = useId()
  const [note, setNote] = useState('')
  const [asked, setAsked] = useState(false)
  const [missing, setMissing] = useState(false)
  const noting = asked || decision.kind === 'named' || decision.noteRequired
  const [chosen, setChosen] = useState<boolean | string | undefined>()
  const decide = (value: boolean | string) => {
    if (decision.noteRequired && note.trim() === '') {
      setMissing(true)
      document.getElementById(noteId)?.focus()
      return
    }
    setChosen(value)
    onAnswer(decisionAnswer(decision, value, note))
  }
  const labels = choiceLabels(decision.choices)
  const options: { value: boolean | string; label: string }[] =
    decision.kind !== 'choice'
      ? [
          {
            value: true,
            label: decision.kind === 'named' && decision.words !== 'approve' ? 'OK' : 'Approve',
          },
          {
            value: false,
            label: decision.kind === 'named' && decision.words !== 'approve' ? 'Not OK' : 'Reject',
          },
        ]
      : decision.choices.map((choice, index) => ({ value: choice, label: labels[index] ?? choice }))
  return (
    <div
      data-card-footer
      className="tw:sticky tw:bottom-0 tw:z-10 tw:flex tw:flex-col tw:gap-3 tw:border-t tw:border-border tw:bg-card tw:pb-1 tw:pt-3"
    >
      {takesNote(decision) && noting && (
        <FormGroup state={missing ? 'error' : undefined}>
          <Label htmlFor={noteId}>
            {noteLabelOf(decision)}
            {decision.noteRequired && <Label.Required />}
          </Label>
          <Textarea
            id={noteId}
            value={note}
            disabled={busy}
            maxLength={10000}
            autoFocus={asked}
            state={missing ? 'error' : undefined}
            aria-required={decision.noteRequired ? true : undefined}
            aria-invalid={missing ? true : undefined}
            onValueChange={(next) => {
              setNote(next)
              if (next.trim() !== '') setMissing(false)
            }}
          />
          {missing && (
            <FormGroup.Error>
              This step needs a note with your answer. Write one, then choose again.
            </FormGroup.Error>
          )}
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
          <ButtonInline color="muted" disabled={busy} onClick={() => setAsked(true)}>
            Add a note
          </ButtonInline>
        )}
      </div>
      {decision.kind === 'named' && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          {final
            ? 'Your answer ends the run.'
            : 'Your answer goes to the next step. It does not stop the run.'}
        </p>
      )}
    </div>
  )
}

const SHORT_VALUE_CHARS = 80
const SHORT_LABEL_CHARS = 12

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

function TaskQuestion({
  task,
  part = 'all',
}: {
  task: WorkflowTask
  part?: 'all' | 'lead' | 'rest'
}) {
  const parts = taskPartsOf(task.task_parts)
  if (!parts) return part === 'rest' ? null : <TaskText source={task.task} />
  const all = groupParts(parts)
  const firstValues = all.findIndex((group) => group.kind === 'values')
  const split = firstValues < 0 ? all.length : firstValues
  const shown = part === 'lead' ? all.slice(0, split) : part === 'rest' ? all.slice(split) : all
  const offset = part === 'rest' ? split : 0
  return (
    <>
      {shown.map((group, at) => {
        const index = at + offset
        return group.kind === 'text' ? (
          <TaskText key={index} source={group.text} />
        ) : (
          <FactList
            key={index}
            facts={group.parts.map((part): Fact => ({
              key: part.key,
              label: part.label,
              value: <PartValue value={part.value} crowded={group.parts.length > 2} />,
            }))}
            layout={
              group.parts.every(
                (part) => isShort(part.value) && part.label.length <= SHORT_LABEL_CHARS,
              )
                ? 'properties'
                : 'stacked'
            }
            label="What this question is about"
          />
        )
      })}
    </>
  )
}

export function OpenRunButton({ href }: { href: string }) {
  return (
    <Button asChild variant="secondary">
      <AppLink href={href}>Open the run</AppLink>
    </Button>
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
  answerFirst = false,
  final = false,
}: {
  task: WorkflowTask
  onAnswer: (answer: Record<string, unknown>) => void
  busy: boolean
  problem: string | undefined
  answerFirst?: boolean
  final?: boolean
}) {
  const fields = useMemo(() => taskFields(task.answer_schema), [task.answer_schema])
  const decision = useMemo(() => decisionOf(fields, task.step), [fields, task.step])
  const [values, setValues] = useState<Record<string, TaskValue>>(() => initialValues(fields))
  const [local, setLocal] = useState<{ field: string; text: string; attempt: number } | undefined>()
  const missing = firstMissing(fields, values)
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
      <TaskQuestion task={task} part={answerFirst ? 'lead' : 'all'} />
      {decision ? (
        <DecisionForm decision={decision} onAnswer={onAnswer} busy={busy} final={final} />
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
          <Button
            type="button"
            variant="primary"
            size="small"
            isLoading={busy}
            disabledReason={missing ? missingText(missing) : undefined}
            onClick={submit}
          >
            Send answer
          </Button>
        </div>
      )}
      {answerFirst && <TaskQuestion task={task} part="rest" />}
      <WaitLine task={task} />
    </div>
  )
}
