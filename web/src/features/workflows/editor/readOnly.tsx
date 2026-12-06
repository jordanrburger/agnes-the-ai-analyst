import type { ReactNode } from 'react'
import { CodeBlock } from '../../../patterns'
import type { FormField, FormValue } from '../../../patterns/FormPage'
import { triggerText, type Obj } from '../present'
import type { Definition } from '../types'
import { DEFAULT_MAX_FAILURES } from './SettingsLine'
import { bindingOptions, fieldName, plainValue, valueAt, type Control } from './fields'

const EMPTY = '—'
const BINDING_REF = /^\$bindings\.[a-z][a-z0-9_]*$/

function words(text: string, definition: Definition): string {
  if (!text.trim()) return EMPTY
  if (!BINDING_REF.test(text)) return text
  return bindingOptions(definition, []).find((option) => option.value === text)?.label ?? text
}

function plainAt(key: string, source: Obj, definition: Definition): string {
  if (key === 'trigger') return triggerText(definition)
  if (key === 'watch.max_failures') {
    const set = valueAt(source, key)
    return typeof set === 'number' || (typeof set === 'string' && set.trim() !== '')
      ? `${set} in a row`
      : `${DEFAULT_MAX_FAILURES} in a row, the default`
  }
  return words(plainValue(key, valueAt(source, key), definition, source), definition)
}

function asText(value: FormValue | undefined): string {
  if (typeof value === 'string') return value
  if (typeof value === 'number') return String(value)
  return ''
}

function fieldValue(
  field: FormField,
  value: FormValue | undefined,
  key: string,
  source: Obj,
  definition: Definition,
): ReactNode {
  if (field.kind === 'toggle') return value === true ? 'Yes' : 'No'
  if (field.kind === 'select') {
    const text = asText(value)
    const option = field.options.find((entry) => entry.value === text)
    return option ? option.label : words(text, definition)
  }
  if (field.kind === 'code') {
    const code = asText(value)
    return code.trim() ? <CodeBlock code={code} label={field.label} wrap /> : EMPTY
  }
  return plainAt(key, source, definition)
}

function toggleGroup(fields: readonly FormField[]): string | null {
  if (fields.length < 2 || fields.some((field) => field.kind !== 'toggle')) return null
  const prefix = fields[0]!.label.split(': ')[0]
  return fields.every((field) => field.label.startsWith(`${prefix}: `)) ? (prefix ?? null) : null
}

function shownRow(name: string, label: string, value: ReactNode): FormField {
  return { kind: 'readonly', name: fieldName(`view-${name}`), label, value }
}

function readOnlyControl(control: Control, source: Obj, definition: Definition): Control {
  const read = () => ({})
  if (!control.write) {
    return {
      key: control.key,
      read,
      fields: control.fields.map((field) => ({ ...field, help: undefined })),
    }
  }
  const values = control.read(source)
  const [first] = control.fields
  if (!first) return { key: control.key, read, fields: [] }
  if (control.label !== undefined) {
    const chosen = control.fields
      .filter((field) => field.kind === 'toggle' && values[field.name] === true)
      .map((field) => field.label)
    return {
      key: control.key,
      read,
      fields: [
        shownRow(control.key, control.label, chosen.length > 0 ? chosen.join(', ') : 'None'),
      ],
    }
  }
  const group = toggleGroup(control.fields)
  if (group !== null) {
    const chosen = control.fields
      .filter((field) => values[field.name] === true)
      .map((field) => field.label.slice(group.length + 2))
    return {
      key: control.key,
      read,
      fields: [shownRow(control.key, group, chosen.length > 0 ? chosen.join(', ') : 'None')],
    }
  }
  const rows = control.shown?.(source)
  if (rows)
    return {
      key: control.key,
      read,
      fields: rows.map((row, index) => shownRow(`${control.key}-${index}`, row.label, row.value)),
    }
  const value =
    control.fields.length === 1
      ? fieldValue(first, values[first.name], control.key, source, definition)
      : plainAt(control.key, source, definition)
  return { key: control.key, read, fields: [shownRow(control.key, first.label, value)] }
}

export function readOnlyControls(
  controls: readonly Control[],
  source: Obj,
  definition: Definition,
): Control[] {
  return controls.map((control) => readOnlyControl(control, source, definition))
}
