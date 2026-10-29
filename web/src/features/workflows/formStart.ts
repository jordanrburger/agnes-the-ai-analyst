import type { FormField, FormValue, FormValues } from '../../patterns/FormPage'
import { humanise } from './taskAnswer'

interface FieldSpec {
  type?: string
  enum?: unknown[]
  maxLength?: number
}

interface FormSchema {
  properties?: Record<string, FieldSpec>
  required?: string[]
}

function labelOf(name: string, required: boolean): string {
  return required ? humanise(name) : `${humanise(name)} (optional)`
}

export function formFields(schema: Record<string, unknown>): FormField[] {
  const typed = schema as FormSchema
  const required = new Set(typed.required ?? [])
  return Object.entries(typed.properties ?? {}).map(([name, spec]): FormField => {
    const isRequired = required.has(name)
    const label = labelOf(name, isRequired)
    if (Array.isArray(spec.enum)) {
      const options = spec.enum.map((value) => ({ value: String(value), label: String(value) }))
      return {
        kind: 'select',
        name,
        label,
        required: isRequired,
        options: isRequired ? options : [{ value: '', label: 'Not answered' }, ...options],
      }
    }
    if (spec.type === 'boolean' && isRequired) {
      return { kind: 'toggle', name, label: humanise(name) }
    }
    if (spec.type === 'boolean') {
      return {
        kind: 'select',
        name,
        label,
        required: false,
        options: [
          { value: '', label: 'Not answered' },
          { value: 'yes', label: 'Yes' },
          { value: 'no', label: 'No' },
        ],
      }
    }
    if (spec.type === 'integer' || spec.type === 'number') {
      return { kind: 'number', name, label, required: isRequired }
    }
    return {
      kind: 'multiline',
      name,
      label,
      required: isRequired,
      minRows: 2,
      maxLength: spec.maxLength,
    }
  })
}

export function formValues(schema: Record<string, unknown>): FormValues {
  const typed = schema as FormSchema
  return Object.fromEntries(
    Object.entries(typed.properties ?? {}).map(([name, spec]): [string, FormValue] => {
      if (spec.type === 'boolean' && !Array.isArray(spec.enum)) {
        return [name, (typed.required ?? []).includes(name) ? false : '']
      }
      if ((spec.type === 'integer' || spec.type === 'number') && !Array.isArray(spec.enum)) {
        return [name, null]
      }
      return [name, '']
    }),
  )
}

export function formAnswers(
  schema: Record<string, unknown>,
  values: FormValues,
): Record<string, unknown> {
  const typed = schema as FormSchema
  const required = new Set(typed.required ?? [])
  const answers: Record<string, unknown> = {}
  for (const [name, spec] of Object.entries(typed.properties ?? {})) {
    const raw = values[name]
    const label = humanise(name)
    if (spec.type === 'boolean' && !Array.isArray(spec.enum)) {
      if (required.has(name)) {
        answers[name] = raw === true
      } else if (raw === 'yes' || raw === 'no') {
        answers[name] = raw === 'yes'
      }
    } else if ((spec.type === 'integer' || spec.type === 'number') && !Array.isArray(spec.enum)) {
      if (raw === null || raw === undefined || raw === '') {
        if (required.has(name)) throw new Error(`${label} needs an answer.`)
        continue
      }
      const parsed = Number(raw)
      if (!Number.isFinite(parsed) || (spec.type === 'integer' && !Number.isInteger(parsed))) {
        const kind = spec.type === 'integer' ? 'a whole number' : 'a number'
        throw new Error(`${label} must be ${kind}.`)
      }
      answers[name] = parsed
    } else {
      const text = typeof raw === 'string' ? raw : ''
      if (Array.isArray(spec.enum) && text !== '' && spec.enum.includes(text)) {
        answers[name] = text
        continue
      }
      if (text.trim() === '') {
        if (required.has(name)) throw new Error(`${label} needs an answer.`)
        continue
      }
      answers[name] = text
    }
  }
  return answers
}
