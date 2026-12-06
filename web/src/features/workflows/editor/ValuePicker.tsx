import { ButtonInline, FieldItem, Textarea, TextInput, useFieldContext } from '@keboola/design'
import { useRef, type ReactNode } from 'react'
import { OverflowMenu, type OverflowMenuItem } from '../../../patterns'
import type { ComputedNode, CustomFieldProps, FormField } from '../../../patterns/FormPage'
import { humanize } from '../present'
import type { EditPreview } from '../types'
import { bindingKindLabel } from './BindingsSection'
import { titleOf, type Titles } from './ops'

export type EditScope = NonNullable<EditPreview['scope'][string]>

export interface ValueItem {
  label: string
  reference: string
  separator?: boolean
  source?: string
  part?: string
}

export interface ValueGroup {
  label: string
  items: ValueItem[]
}

const RUN_WORDS: Record<string, string> = {
  previous_success: 'Whether the last run succeeded',
  id: 'This run’s id',
  trigger_kind: 'How this run started',
  started_at: 'When this run started',
  input: 'What this run started with',
}

const REWORK: ValueItem[] = [
  { label: 'Why it was sent back', reference: '$rework.feedback.reason' },
  { label: 'The step that was sent back', reference: '$rework.feedback.step' },
  { label: 'What was sent back', reference: '$rework.feedback.payload' },
]

function withFields(
  label: string,
  reference: string,
  fields: readonly string[],
  first: boolean,
): ValueItem[] {
  if (fields.length === 0) return [{ label, reference, separator: !first }]
  return [
    { label: `${label}, all of it`, reference, separator: !first },
    ...fields.map((field) => ({
      label: `${label}: ${humanize(field).toLowerCase()}`,
      reference: `${reference}.${field}`,
      source: label,
      part: humanize(field).toLowerCase(),
    })),
  ]
}

export function valueGroups(scope: EditScope, titles: Titles): ValueGroup[] {
  const groups: ValueGroup[] = []
  const steps = scope.steps.flatMap((step, index) =>
    withFields(titleOf(titles, step.name), `$${step.name}.output`, step.fields, index === 0),
  )
  if (steps.length > 0) groups.push({ label: 'From an earlier step', items: steps })
  const loop = scope.loop.flatMap((entry, index) =>
    withFields(
      `The current ${humanize(entry.name).toLowerCase()}`,
      `$${entry.name}`,
      entry.fields,
      index === 0,
    ),
  )
  if (loop.length > 0) groups.push({ label: 'From the current item', items: loop })
  if (scope.rework) groups.push({ label: 'Why it was sent back', items: REWORK })
  if (scope.bindings.length > 0)
    groups.push({
      label: 'A binding',
      items: scope.bindings.map((binding) => ({
        label: `${humanize(binding.name)} (${bindingKindLabel(binding.kind).toLowerCase()})`,
        reference: `$bindings.${binding.name}`,
      })),
    })
  const run = scope.run.flatMap((entry) =>
    entry.fields.length === 0
      ? [{ label: RUN_WORDS[entry.name] ?? humanize(entry.name), reference: `$run.${entry.name}` }]
      : withFields(
          RUN_WORDS[entry.name] ?? humanize(entry.name),
          `$run.${entry.name}`,
          entry.fields,
          false,
        ),
  )
  if (run.length > 0) groups.push({ label: 'About this run', items: run })
  return groups
}

export function insertReference(
  text: string,
  start: number,
  end: number,
  reference: string,
): { value: string; caret: number } {
  const from = Math.max(0, Math.min(start, text.length))
  const to = Math.max(from, Math.min(end, text.length))
  const before = text.slice(0, from)
  const after = text.slice(to)
  const lead = before !== '' && !/[\s([{"'“‘]$/.test(before) ? ' ' : ''
  const trail = /^[\w$]/.test(after) ? ' ' : ''
  return {
    value: `${before}${lead}${reference}${trail}${after}`,
    caret: before.length + lead.length + reference.length,
  }
}

export const SCOPE_LOADING = 'The values in reach of this step are being checked.'
export const SCOPE_UNKNOWN =
  'The values in reach of this step could not be worked out. Fix the problems in the steps before it first.'

const REFERENCE = /\$[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+|\[\d+\])*/g

export function usesFromGroups(text: string, groups: readonly ValueGroup[] | null): string[] {
  const items = (groups ?? []).flatMap((group) => group.items)
  const out: string[] = []
  const parts = new Map<string, string[]>()
  for (const match of text.matchAll(REFERENCE)) {
    const reference = match[0]
    const item = items
      .filter(
        (entry) => reference === entry.reference || reference.startsWith(`${entry.reference}.`),
      )
      .sort((a, b) => b.reference.length - a.reference.length)[0]
    if (!item) continue
    if (item.source !== undefined && item.part !== undefined) {
      const seen = parts.get(item.source)
      if (!seen) {
        parts.set(item.source, [item.part])
        out.push(item.source)
      } else if (!seen.includes(item.part)) seen.push(item.part)
    } else if (!out.includes(item.label)) out.push(item.label)
  }
  return out.map((entry) => {
    const fields = parts.get(entry)
    return fields ? `${entry}: ${fields.join(', ')}` : entry
  })
}

export function menuItems(
  groups: readonly ValueGroup[] | null,
  insert: (reference: string) => void,
  waiting = SCOPE_LOADING,
): OverflowMenuItem[] {
  if (groups === null)
    return [
      {
        label: 'Nothing to insert yet',
        disabled: true,
        disabledReason: waiting,
        onSelect: () => {},
      },
    ]
  return groups.map((group) => ({
    label: group.label,
    items: group.items.map((item) => ({
      label: item.label,
      separator: item.separator,
      keepFocus: true,
      onSelect: () => insert(item.reference),
    })),
  }))
}

type Element = HTMLTextAreaElement | HTMLInputElement

function RefInput({
  label,
  help,
  tooltip,
  required,
  maxLength,
  long,
  groups,
  waiting,
}: CustomFieldProps & {
  tooltip?: ReactNode
  required?: boolean
  maxLength?: number
  long: boolean
  groups: readonly ValueGroup[] | null
  waiting?: string
}) {
  const field = useFieldContext<string>()
  const element = useRef<Element | null>(null)
  const caret = useRef<{ start: number; end: number } | null>(null)
  const remember = () => {
    const now = element.current
    if (!now) return
    caret.current = {
      start: now.selectionStart ?? now.value.length,
      end: now.selectionEnd ?? now.value.length,
    }
  }
  const insert = (reference: string) => {
    const text = String(field.state.value ?? '')
    const at = caret.current ?? { start: text.length, end: text.length }
    const next = insertReference(text, at.start, at.end, reference)
    field.handleChange(next.value)
    caret.current = { start: next.caret, end: next.caret }
    window.setTimeout(() => {
      const now = element.current
      if (!now) return
      now.focus()
      now.setSelectionRange(next.caret, next.caret)
    }, 0)
  }
  const blur = () => {
    remember()
    field.handleBlur()
  }
  const value = String(field.state.value ?? '')
  const uses = usesFromGroups(value, groups)
  const usesLine =
    uses.length > 0 ? (
      <span className="tw:block tw:text-sm tw:text-muted-foreground">Uses: {uses.join('; ')}</span>
    ) : null
  return (
    <FieldItem
      label={label}
      help={help}
      tooltip={tooltip}
      required={required}
      action={
        <OverflowMenu
          label={`Insert a value into ${label}`}
          align="end"
          items={menuItems(groups, insert, waiting)}
          trigger={
            <ButtonInline type="button" aria-label={`Insert a value into ${label}`}>
              Insert a value
            </ButtonInline>
          }
        />
      }
    >
      {(control) => (
        <>
          {long ? (
            <Textarea
              {...control}
              ref={(node: HTMLTextAreaElement | null) => {
                element.current = node
              }}
              value={value}
              minRows={3}
              maxLength={maxLength}
              onValueChange={field.handleChange}
              onBlur={blur}
            />
          ) : (
            <TextInput
              {...control}
              ref={(node: HTMLInputElement | null) => {
                element.current = node
              }}
              value={value}
              maxLength={maxLength}
              onValueChange={field.handleChange}
              onBlur={blur}
            />
          )}
          {usesLine}
        </>
      )}
    </FieldItem>
  )
}

export function refTextField(spec: {
  name: string
  label: string
  help?: ComputedNode
  tooltip?: ReactNode
  required?: boolean
  maxLength?: number
  long: boolean
  groups: readonly ValueGroup[] | null
  waiting?: string
  problems?: readonly string[]
}): FormField {
  return {
    kind: 'custom',
    name: spec.name,
    label: spec.label,
    help: spec.help,
    tooltip: spec.tooltip,
    problems: spec.problems,
    render: (field) => (
      <RefInput
        {...field}
        tooltip={spec.tooltip}
        required={spec.required}
        maxLength={spec.maxLength}
        long={spec.long}
        groups={spec.groups}
        waiting={spec.waiting}
      />
    ),
  }
}
