import type { ReactNode } from 'react'
import type { FormField, FormValue, FormValues, SelectOption } from '../../../patterns/FormPage'
import { pluralize } from '../../../patterns/pluralize'
import { describeCondition } from '../conditions'
import {
  paramFields,
  paramHelp,
  paramText,
  paramValue,
  type ParamField,
} from '../../job-params/jobParams'
import { describeApproval } from '../plain'
import {
  answerFields,
  clip,
  humanize,
  isObj,
  list,
  scheduleText,
  str,
  triggerText,
  type Obj,
} from '../present'
import type {
  ContractInput,
  ContractView,
  Definition,
  EditorCatalogue,
  EditorField,
  EditorKey,
} from '../types'
import {
  bindingAddLabel,
  bindingChecklistField,
  bindingEntries,
  creatableKinds,
  bindingField,
  bindingUses,
  usedByText,
  type BindingTools,
} from './BindingsSection'
import { stepTitles } from './ops'
import { flatRows, outputFieldsField, schemaText } from './OutputFields'
import {
  refTextField,
  SCOPE_LOADING,
  SCOPE_UNKNOWN,
  valueGroups,
  type EditScope,
  type ValueGroup,
} from './ValuePicker'

export interface Control {
  key: string
  fields: FormField[]
  read: (source: Obj) => FormValues
  write?: (values: FormValues, source: Obj) => unknown
}

export interface AppJobChoices {
  apps: readonly { slug: string; name: string; account: string }[]
  jobs: readonly { name: string; words?: string; ownSchedule: boolean; params?: unknown }[]
  loading: boolean
  grant: (app: string, job: string) => ReactNode
  appHelp: (help: string, app: string) => ReactNode
}

export interface ControlContext {
  definition: Definition
  contracts: ReadonlyMap<string, ContractView>
  problems: (key: string) => readonly string[]
  scope?: EditScope | null
  bindings?: BindingTools
  instance?: boolean
  appJobs?: AppJobChoices
}

const OWN_SCHEDULE = 'Runs on its own schedule; set it to manual first'
const PARAM_UNSET = ' not set'

function appJobControl(
  key: string,
  base: { label: string; help: string; required: boolean },
  kind: 'app' | 'job',
  source: Obj,
  ctx: ControlContext,
): Control {
  const current = textOf(valueAt(source, key))
  const choices = ctx.appJobs
  if (!choices) return readonly(key, base.label, current || 'Not chosen yet', base.help)
  const name = fieldName(key)
  if (kind === 'app') {
    const options = choices.apps.map((app) => ({
      value: app.slug,
      label: app.name,
      hint: `as ${app.account}`,
    }))
    return single(
      {
        kind: 'select',
        name,
        label: base.label,
        required: base.required,
        options: withCurrent(options, current),
        help: (values: FormValues) =>
          choices.loading
            ? 'Loading the apps that run as a service account…'
            : choices.appHelp(
                `${base.help} Only apps bound to an active service account are listed.`,
                textOf(values[name]),
              ),
        problems: ctx.problems(key),
      },
      key,
      textOf,
    )
  }
  const app = textOf(valueAt(source, 'input.app'))
  const options = choices.jobs.map((job) => ({
    value: job.name,
    label: job.name,
    hint: job.words,
    unavailable: job.ownSchedule ? OWN_SCHEDULE : undefined,
  }))
  const scheduled = choices.jobs.some((job) => job.ownSchedule)
    ? 'A job that runs on its own schedule cannot be picked: set it to manual in the app first. '
    : ''
  return single(
    {
      kind: 'select',
      name,
      label: base.label,
      required: base.required,
      options: withCurrent(options, current),
      help: (values: FormValues) =>
        !app
          ? 'Pick the app first.'
          : choices.loading
            ? 'Loading the app’s jobs…'
            : [scheduled, choices.grant(app, textOf(values[name]))],
      problems: ctx.problems(key),
    },
    key,
    textOf,
  )
}

export const UNCHANGED = Symbol('unchanged')
export const YAML_ONLY_HELP = 'Changed in the YAML only.'
const OWNER = '~owner'
const NO_PROBLEMS: readonly string[] = []
const BINDING_REF = /^\$bindings\.([a-z][a-z0-9_]*)$/

const KIND_OF: Record<string, string> = {
  agent: 'agent',
  call: 'call',
  human: 'human',
  workflow: 'workflow',
  dedupe: 'by',
  switch: 'switch',
  fork: 'fork',
  loop: 'for',
  rework: 'rework',
  group: 'do',
}

export function catalogueKind(stepKind: string): string {
  return KIND_OF[stepKind] ?? stepKind
}

export function fieldName(key: string): string {
  return key.replace(/[^A-Za-z0-9_-]/g, '-')
}

export function valueAt(source: unknown, key: string): unknown {
  let node: unknown = source
  for (const part of key.split('.')) {
    if (Array.isArray(node) && /^\d+$/.test(part)) node = node[Number(part)]
    else if (isObj(node)) node = node[part]
    else return undefined
  }
  return node
}

function textOf(value: unknown): string {
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return ''
}

function textValue(value: FormValue | undefined): string | null {
  return typeof value === 'string' && value.trim() !== '' ? value : null
}

function numberValue(value: FormValue | undefined): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '' && Number.isFinite(Number(value)))
    return Number(value)
  return null
}

function bindingKindOf(entry: unknown): string | null {
  if (!isObj(entry)) return null
  return Object.keys(entry).find((key) => key !== 'owner') ?? null
}

export function bindingOptions(definition: Definition, kinds: readonly string[]): SelectOption[] {
  const bindings = isObj(definition.bindings) ? definition.bindings : {}
  return Object.entries(bindings).flatMap(([name, entry]) => {
    const kind = bindingKindOf(entry)
    if (!kind || (kinds.length > 0 && !kinds.includes(kind))) return []
    const value = isObj(entry) ? entry[kind] : undefined
    const shown = typeof value === 'string' && value ? ` (${clip(value, 48)})` : ''
    return [{ value: `$bindings.${name}`, label: `${humanize(name)}${shown}` }]
  })
}

function withCurrent(options: SelectOption[], current: string): SelectOption[] {
  if (!current || options.some((option) => option.value === current)) return options
  const label = current.startsWith('$') ? current : `Fixed value: ${clip(current, 48)}`
  return [...options, { value: current, label }]
}

const BINDING_LIST_HELP =
  'Each entry is a binding of this workflow; changing it changes it in every step that uses it.'

function noBindingsHelp(help: string, options: SelectOption[], creatable = false): string {
  if (options.length > 0) return help
  return creatable
    ? `${help} This workflow has no binding of a kind this field takes yet; use Add a binding… to add one.`
    : `${help} This workflow has no binding of a kind this field takes yet.`
}

export function plainValue(key: string, value: unknown, definition: Definition): string {
  if (key === 'approval') return describeApproval(value)?.title ?? 'No approval'
  if (key.startsWith('trigger.')) return triggerText(definition)
  if (key === 'output_schema' || key.endsWith('.output_schema'))
    return answerFields(value) || 'One text field'
  if (key === 'consents' && Array.isArray(value)) return pluralize(value.length, 'consent')
  if (key === 'tests' && Array.isArray(value)) return pluralize(value.length, 'test')
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  if (Array.isArray(value)) {
    const texts = value.filter((item): item is string => typeof item === 'string')
    return texts.length === value.length ? texts.join('; ') : pluralize(value.length, 'entry')
  }
  if (value === null || value === undefined) return '—'
  return clip(JSON.stringify(value), 160)
}

function paramFormField(
  field: ParamField,
  name: string,
  problems: readonly string[],
  ctx: ControlContext,
): FormField {
  const help = paramHelp(field)
  if (field.kind === 'yesno' || field.kind === 'choice') {
    const listed =
      field.kind === 'yesno'
        ? [
            { value: 'true', label: 'Yes' },
            { value: 'false', label: 'No' },
          ]
        : field.options.map((word) => ({ value: word, label: word }))
    return {
      kind: 'select',
      name,
      label: field.label,
      help,
      required: field.required,
      options: field.required ? listed : [{ value: PARAM_UNSET, label: 'Not set' }, ...listed],
      problems,
    }
  }
  if (field.kind === 'list' || field.kind === 'json')
    return {
      kind: 'multiline',
      name,
      label: field.label,
      help,
      required: field.required,
      minRows: 3,
      problems,
    }
  return refTextField({
    name,
    label: field.label,
    help,
    required: field.required,
    long: false,
    groups: refGroups(ctx),
    waiting: refWaiting(ctx),
    problems,
  })
}

function unsetSelect(field: ParamField): boolean {
  return !field.required && (field.kind === 'yesno' || field.kind === 'choice')
}

function shownText(field: ParamField, value: unknown): string {
  const text = paramText(field, value)
  return text === '' && unsetSelect(field) ? PARAM_UNSET : text
}

function jobParamsControl(
  key: string,
  base: { label: string; help: string; required: boolean },
  source: Obj,
  ctx: ControlContext,
): Control {
  const current = valueAt(source, key)
  const job = textOf(valueAt(source, 'input.job'))
  const fields = paramFields(ctx.appJobs?.jobs.find((entry) => entry.name === job)?.params)
  if (fields.length === 0 || (current !== undefined && current !== null && !isObj(current))) {
    if (current === undefined || current === null) return { key, fields: [], read: () => ({}) }
    const why = !job
      ? 'Pick the job first.'
      : fields.length === 0
        ? 'The job declares no params, or they are still loading; change them in YAML.'
        : 'The params come from one reference; change them in YAML.'
    return readonly(key, base.label, plainValue(key, current, ctx.definition), why)
  }
  const names = new Map(fields.map((field) => [field.name, fieldName(`${key}.${field.name}`)]))
  const nameOf = (field: ParamField) => names.get(field.name) ?? fieldName(`${key}.${field.name}`)
  return {
    key,
    fields: fields.map((field) =>
      paramFormField(field, nameOf(field), ctx.problems(`${key}.${field.name}`), ctx),
    ),
    read: (from) => {
      const value = valueAt(from, key)
      const held = isObj(value) ? value : {}
      return Object.fromEntries(
        fields.map((field) => [nameOf(field), shownText(field, held[field.name])]),
      )
    },
    write: (values, from) => {
      const before = valueAt(from, key)
      const out: Obj = isObj(before)
        ? Object.fromEntries(Object.entries(before).filter(([name]) => !names.has(name)))
        : {}
      const held = isObj(before) ? before : {}
      for (const field of fields) {
        const raw = values[nameOf(field)]
        if (raw === undefined) {
          if (held[field.name] !== undefined) out[field.name] = held[field.name]
          continue
        }
        const text = textOf(raw)
        if (field.name in held && text === shownText(field, held[field.name])) {
          out[field.name] = held[field.name]
          continue
        }
        const value =
          unsetSelect(field) && text === PARAM_UNSET ? undefined : paramValue(field, text)
        if (value !== undefined) out[field.name] = value
      }
      return Object.keys(out).length > 0 ? out : null
    },
  }
}

function readonly(key: string, label: string, value: string, help?: string): Control {
  return {
    key,
    fields: [{ kind: 'readonly', name: fieldName(`ro-${key}`), label, value, help }],
    read: () => ({}),
  }
}

function single(field: FormField, key: string, read: (value: unknown) => FormValue): Control {
  return {
    key,
    fields: [field],
    read: (source) => ({ [field.name]: read(valueAt(source, key)) }),
    write: (values) => {
      const value = values[field.name]
      if (field.kind === 'number') return numberValue(value)
      if (field.kind === 'toggle') return value === true ? true : null
      return textValue(value)
    },
  }
}

function textControl(
  key: string,
  base: Pick<EditorField, 'label' | 'help' | 'required' | 'limits'>,
  ctx: ControlContext,
  long: boolean,
): Control {
  const name = fieldName(key)
  const maxLength = base.limits?.max_length ?? undefined
  const field: FormField = long
    ? {
        kind: 'multiline',
        name,
        label: base.label,
        help: base.help,
        required: base.required,
        maxLength,
        minRows: 3,
        problems: ctx.problems(key),
      }
    : {
        kind: 'text',
        name,
        label: base.label,
        help: base.help,
        required: base.required,
        maxLength,
        problems: ctx.problems(key),
      }
  return single(field, key, textOf)
}

function refGroups(ctx: ControlContext): ValueGroup[] | null {
  return ctx.scope ? valueGroups(ctx.scope, stepTitles(ctx.definition)) : null
}

function refWaiting(ctx: ControlContext): string {
  return ctx.scope === null ? SCOPE_UNKNOWN : SCOPE_LOADING
}

function conditionHelp(name: string, fallback: string): (values: FormValues) => string {
  return (values) => {
    const text = textOf(values[name])
    return text.trim() ? describeCondition(text).text : fallback
  }
}

function refControl(
  key: string,
  base: Pick<EditorField, 'label' | 'help' | 'required' | 'limits'>,
  ctx: ControlContext,
  long: boolean,
  condition = false,
): Control {
  const name = fieldName(key)
  return single(
    refTextField({
      name,
      label: base.label,
      help: condition ? conditionHelp(name, base.help) : base.help,
      tooltip: condition ? base.help : undefined,
      required: base.required,
      maxLength: base.limits?.max_length ?? undefined,
      long,
      groups: refGroups(ctx),
      waiting: refWaiting(ctx),
      problems: ctx.problems(key),
    }),
    key,
    textOf,
  )
}

function numberControl(
  key: string,
  base: Pick<EditorField, 'label' | 'help' | 'required' | 'limits'>,
  ctx: ControlContext,
): Control {
  const limits = base.limits
  return single(
    {
      kind: 'number',
      name: fieldName(key),
      label: base.label,
      help: base.help,
      required: base.required,
      min: limits?.exclusive_minimum ? undefined : (limits?.minimum ?? undefined),
      max: limits?.maximum ?? undefined,
      problems: ctx.problems(key),
    },
    key,
    (value) => (typeof value === 'number' ? value : null),
  )
}

function selectControl(
  key: string,
  base: Pick<EditorField, 'label' | 'help' | 'required'>,
  options: SelectOption[],
  current: unknown,
  ctx: ControlContext,
): Control {
  const shown = withCurrent(options, textOf(current))
  return single(
    {
      kind: 'select',
      name: fieldName(key),
      label: base.label,
      help: noBindingsHelp(base.help, shown),
      required: base.required,
      options: shown,
      problems: ctx.problems(key),
    },
    key,
    textOf,
  )
}

function sharedHelp(
  name: string,
  help: string,
  ctx: ControlContext,
): (values: FormValues) => string {
  const uses = bindingUses(ctx.definition)
  const titles = stepTitles(ctx.definition)
  return (values) => {
    const match = BINDING_REF.exec(textOf(values[name]))
    const binding = match?.[1]
    const shared =
      binding && (uses.get(binding)?.steps.length ?? 0) > 1
        ? usedByText(binding, uses, titles)
        : null
    return shared ? `${help} ${shared}` : help
  }
}

function bindingControl(
  key: string,
  base: Pick<EditorField, 'label' | 'help' | 'required'>,
  kinds: readonly string[],
  current: unknown,
  ctx: ControlContext,
): Control {
  const name = fieldName(key)
  const options = withCurrent(bindingOptions(ctx.definition, kinds), textOf(current))
  return single(
    bindingField({
      name,
      label: base.label,
      help: sharedHelp(name, noBindingsHelp(base.help, options, !!ctx.bindings), ctx),
      required: base.required,
      options,
      kinds,
      tools: ctx.bindings,
      problems: ctx.problems(key),
    }),
    key,
    textOf,
  )
}

const CONNECTION_TOOL = /^\$bindings\.([a-z][a-z0-9_]*)\.(.+)$/

function connectionTools(chosen: readonly string[], known: ReadonlySet<string>): FormField[] {
  const shown = chosen
    .filter((tool) => !known.has(tool))
    .map((tool) => {
      const match = CONNECTION_TOOL.exec(tool)
      return match ? `${match[2]} of ${humanize(match[1]!)}` : tool
    })
  if (shown.length === 0) return []
  return [
    {
      kind: 'readonly',
      name: fieldName('ro-tools-elsewhere'),
      label: 'May use (tools of a connection)',
      value: shown.join('; '),
      help: YAML_ONLY_HELP,
    },
  ]
}

function bindingListControl(
  key: string,
  base: Pick<EditorField, 'label' | 'help' | 'required'>,
  kinds: readonly string[],
  current: unknown,
  ctx: ControlContext,
): Control {
  const choices = bindingEntries(ctx.definition)
    .filter((entry) => kinds.length === 0 || kinds.includes(entry.kind))
    .map((entry) => ({
      reference: `$bindings.${entry.name}`,
      name: entry.name,
      kind: entry.kind,
      value: entry.value,
    }))
  const known = new Set(choices.map((choice) => choice.reference))
  const others = list(current)
    .filter((item) => typeof item !== 'string' || !known.has(item))
    .map((item) => plainValue(key, item, ctx.definition))
  const problems = ctx.problems(key)
  if (choices.length === 0 && !ctx.bindings)
    return readonly(
      key,
      base.label,
      others.length > 0 ? others.join(', ') : 'None chosen yet',
      [noBindingsHelp(base.help, []), ...problems].join(' '),
    )
  const name = fieldName(key)
  const adding =
    creatableKinds(kinds, ctx.bindings).length > 0
      ? ` This workflow has no binding of a kind this field takes yet; use ${bindingAddLabel(kinds)} to add one.`
      : ' This workflow has no binding of a kind this field takes yet.'
  const help =
    choices.length === 0
      ? `${base.help ?? ''}${adding}`.trim()
      : [base.help, others.length === 0 ? BINDING_LIST_HELP : null].filter(Boolean).join(' ')
  return {
    key,
    fields: [
      bindingChecklistField({
        name,
        label: base.label,
        help,
        choices,
        fixed: others,
        kinds,
        tools: ctx.bindings,
        problems,
      }),
    ],
    read: (source) => ({
      [name]: list(valueAt(source, key))
        .filter((item): item is string => typeof item === 'string' && known.has(item))
        .join('\n'),
    }),
    write: (values, source) => {
      const kept = list(valueAt(source, key)).filter(
        (item) => typeof item !== 'string' || !known.has(item),
      )
      const picked = textOf(values[name])
        .split('\n')
        .filter((item) => item !== '')
      const next = [...kept, ...picked]
      return next.length > 0 ? next : null
    },
  }
}

function toolsControl(field: EditorField, current: unknown, ctx: ControlContext): Control {
  const options = field.options ?? []
  const chosen = list(current).filter((item): item is string => typeof item === 'string')
  const known = new Set(options.map((option) => option.value))
  if (options.length === 0) {
    return {
      key: field.key,
      fields: [
        {
          kind: 'readonly',
          name: fieldName(`ro-${field.key}`),
          label: 'May use',
          value: chosen.length > 0 ? 'Only tools of a connection' : 'None',
          help: 'This Agnes offers no read-only tools to choose from.',
        },
        ...connectionTools(chosen, known),
      ],
      read: () => ({}),
    }
  }
  const names = options.map((_, index) => fieldName(`${field.key}-${index}`))
  const problems = ctx.problems(field.key)
  return {
    key: field.key,
    fields: [
      ...options.map((option, index): FormField => ({
        kind: 'toggle',
        name: names[index]!,
        label: option.label,
        help: ctx.contracts.get(option.value)?.description,
        problems: index === 0 ? problems : NO_PROBLEMS,
      })),
      ...connectionTools(chosen, known),
    ],
    read: (source) => {
      const chosen = list(valueAt(source, field.key))
      return Object.fromEntries(
        options.map((option, index) => [names[index]!, chosen.includes(option.value)]),
      )
    },
    write: (values, source) => {
      const known = new Set(options.map((option) => option.value))
      const kept = list(valueAt(source, field.key)).filter(
        (item) => typeof item !== 'string' || !known.has(item),
      )
      const picked = options
        .filter((_, index) => values[names[index]!] === true)
        .map((option) => option.value)
      const next = [...kept, ...picked]
      return next.length > 0 ? next : null
    },
  }
}

function conditionControls(field: EditorField, source: Obj, ctx: ControlContext): Control[] {
  const [head, , tail] = field.key.split('.')
  if (!head || !tail) return []
  return list(source[head]).flatMap((entry, index) => {
    if (!isObj(entry) || (!(tail in entry) && 'default' in entry)) return []
    const key = `${head}.${index}.${tail}`
    return [
      refControl(
        key,
        {
          label: `${field.label} of case ${index + 1}`,
          help: field.help,
          required: field.required,
        },
        ctx,
        false,
        true,
      ),
    ]
  })
}

function contractOf(source: Obj, ctx: ControlContext): ContractView | undefined {
  return ctx.contracts.get(str(source.call) || str(source.action))
}

function inputControl(
  input: ContractInput,
  contract: ContractView,
  source: Obj,
  ctx: ControlContext,
): Control {
  const key = `input.${input.name}`
  const base = { label: input.label, help: input.help, required: input.required }
  const current = valueAt(source, key)
  switch (input.control) {
    case 'service_app':
      return appJobControl(key, base, 'app', source, ctx)
    case 'service_job':
      return appJobControl(key, base, 'job', source, ctx)
    case 'job_params':
      return jobParamsControl(key, base, source, ctx)
    case 'binding':
      return input.type === 'string_list'
        ? bindingListControl(key, base, input.binding_kinds ?? [], current, ctx)
        : bindingControl(key, base, input.binding_kinds ?? [], current, ctx)
    case 'number':
      return numberControl(key, base, ctx)
    case 'text_with_refs':
      return refControl(key, base, ctx, true)
    case 'code':
      return single(
        {
          kind: 'code',
          name: fieldName(key),
          label: input.label,
          help: input.help,
          required: input.required,
          mode: 'text/x-sql',
          problems: ctx.problems(key),
        },
        key,
        textOf,
      )
    case 'multiline': {
      const name = fieldName(key)
      return {
        key,
        fields: [
          {
            kind: 'multiline',
            name,
            label: input.label,
            help: input.help ? `${input.help} One per line.` : 'One per line.',
            required: input.required,
            minRows: 3,
            problems: ctx.problems(key),
          },
        ],
        read: (body) =>
          ({
            [name]: list(valueAt(body, key))
              .map((item) => textOf(item))
              .join('\n'),
          }) satisfies FormValues,
        write: (values) => {
          const lines = textOf(values[name])
            .split('\n')
            .map((line) => line.trim())
            .filter(Boolean)
          return lines.length > 0 ? lines : null
        },
      }
    }
    default:
      return readonly(
        key,
        input.label,
        plainValue(key, current, ctx.definition),
        `${contract.title} takes this in a shape the diagram does not edit yet. ${YAML_ONLY_HELP}`,
      )
  }
}

function inputControls(source: Obj, ctx: ControlContext): Control[] {
  const contract = contractOf(source, ctx)
  if (!contract) return []
  return contract.inputs.map((input) => inputControl(input, contract, source, ctx))
}

const STAGE = /^(agent|person)(?:\((\$bindings\.[a-z][a-z0-9_]*)\))?$/

interface Approval {
  mode: string
  agent: string
  person: string
}

function approvalOf(value: unknown): Approval | null {
  if (value === undefined || value === null) return { mode: '', agent: '', person: '' }
  if (value === 'none') return { mode: 'none', agent: '', person: '' }
  const stages = Array.isArray(value) ? value : [value]
  if (stages.length === 0 || stages.length > 2) return null
  const parsed = stages.map((stage) => (typeof stage === 'string' ? STAGE.exec(stage) : null))
  if (parsed.some((match) => match === null)) return null
  const agent = parsed.find((match) => match![1] === 'agent')
  const person = parsed.find((match) => match![1] === 'person')
  if (stages.length === 2 && (!agent || !person || parsed[0] !== agent)) return null
  return {
    mode: agent && person ? 'agent_person' : agent ? 'agent' : 'person',
    agent: agent?.[2] ?? '',
    person: person ? (person[2] ?? OWNER) : '',
  }
}

function approvalControl(field: EditorField, source: Obj, ctx: ControlContext): Control {
  const current = source.approval
  const parsed = approvalOf(current)
  if (!parsed)
    return readonly(
      field.key,
      field.label,
      plainValue('approval', current, ctx.definition),
      `Written as an expression or a list. ${YAML_ONLY_HELP}`,
    )
  if (ctx.instance)
    return readonly(
      field.key,
      field.label,
      parsed.mode === '' || parsed.mode === 'none'
        ? 'Nobody'
        : plainValue('approval', current, ctx.definition),
      'A service workflow starts its granted job without an approval.',
    )
  const contract = contractOf(source, ctx)
  const needsPerson = contract?.requires_person_approval === true
  const onlyReads = contract?.effect === 'read' && !needsPerson
  if (onlyReads && (parsed.mode === '' || parsed.mode === 'none'))
    return readonly(field.key, field.label, 'Not needed: this action only reads.')
  const personReason = 'This action always needs a person to approve it.'
  const readReason = 'This action only reads, so it needs no approval.'
  const modes: SelectOption[] = [
    { value: 'none', label: 'Nobody', unavailable: needsPerson ? personReason : undefined },
    {
      value: 'agent',
      label: 'An agent',
      unavailable: needsPerson ? personReason : onlyReads ? readReason : undefined,
    },
    { value: 'person', label: 'A person', unavailable: onlyReads ? readReason : undefined },
    {
      value: 'agent_person',
      label: 'An agent, then a person',
      unavailable: onlyReads ? readReason : undefined,
    },
  ]
  const mode = fieldName(`${field.key}-mode`)
  const agent = fieldName(`${field.key}-agent`)
  const person = fieldName(`${field.key}-person`)
  const agents = withCurrent(bindingOptions(ctx.definition, ['agent']), parsed.agent)
  const creatable = !!ctx.bindings
  const people = [
    { value: OWNER, label: 'The owner (or a deputy)' },
    ...withCurrent(bindingOptions(ctx.definition, ['person', 'role']), parsed.person).filter(
      (option) => option.value !== OWNER,
    ),
  ]
  const hasAgent = (values: FormValues) =>
    values[mode] === 'agent' || values[mode] === 'agent_person'
  const hasPerson = (values: FormValues) =>
    values[mode] === 'person' || values[mode] === 'agent_person'
  return {
    key: field.key,
    fields: [
      {
        kind: 'select',
        name: mode,
        label: field.label,
        help: parsed.mode === '' ? `${field.help} Not chosen yet.` : field.help,
        options: modes,
        problems: ctx.problems(field.key),
      },
      bindingField({
        name: agent,
        label: 'Approving agent',
        help: (values) =>
          textOf(values[agent])
            ? 'The agent that checks the action before it runs.'
            : noBindingsHelp(
                'Pick the agent that checks the action before it runs; the approval stays as it was until you do.',
                agents,
                creatable,
              ),
        options: agents,
        kinds: ['agent'],
        tools: ctx.bindings,
        visibleWhen: hasAgent,
      }),
      bindingField({
        name: person,
        label: 'Approving person',
        help: 'The person who approves the action before it runs.',
        options: people,
        kinds: ['person', 'role'],
        tools: ctx.bindings,
        visibleWhen: hasPerson,
      }),
    ],
    read: (body) => {
      const read = approvalOf(body.approval) ?? parsed
      return { [mode]: read.mode, [agent]: read.agent, [person]: read.person || OWNER }
    },
    write: (values) => {
      const chosen = textOf(values[mode])
      const agentRef = textOf(values[agent])
      const personRef = textOf(values[person])
      const agentStage = `agent(${agentRef})`
      const personStage = personRef && personRef !== OWNER ? `person(${personRef})` : 'person'
      if (chosen === 'none') return 'none'
      if (chosen === 'person') return personStage
      if (!agentRef) return UNCHANGED
      if (chosen === 'agent') return agentStage
      if (chosen === 'agent_person') return [agentStage, personStage]
      return UNCHANGED
    },
  }
}

function triggerMode(trigger: unknown): string | null {
  if (trigger === undefined || trigger === null || trigger === 'manual') return 'manual'
  if (!isObj(trigger)) return null
  if ('schedule' in trigger) return 'schedule'
  if ('webhook' in trigger) return 'webhook'
  if ('manual' in trigger) return 'manual'
  return null
}

function triggerControl(field: EditorField, ctx: ControlContext): Control {
  const trigger = ctx.definition.trigger
  const shown = triggerMode(trigger)
  if (shown === null)
    return readonly(field.key, field.label, triggerText(ctx.definition), YAML_ONLY_HELP)
  const mode = fieldName(`${field.key}-mode`)
  const schedule = fieldName(`${field.key}-schedule`)
  const atSchedule = ctx.problems(`${field.key}.schedule`)
  const problems = ctx.problems(field.key).filter((text) => !atSchedule.includes(text))
  return {
    key: field.key,
    fields: [
      {
        kind: 'select',
        name: mode,
        label: field.label,
        help: field.help,
        required: true,
        options: field.options ?? [],
        problems: problems.length > 0 ? problems : NO_PROBLEMS,
      },
      {
        kind: 'text',
        name: schedule,
        label: 'Schedule',
        required: true,
        placeholder: 'every 3h',
        help: (values) => {
          const text = textOf(values[schedule]).trim()
          return text
            ? `Runs ${scheduleText(text)}.`
            : 'every 30m, every 3h, after 30m, or cron 0 8 * * 1-5 (in UTC).'
        },
        visibleWhen: (values) => values[mode] === 'schedule',
        problems: atSchedule,
      },
    ],
    read: (definition) => {
      const value = definition.trigger
      return {
        [mode]: triggerMode(value) ?? 'manual',
        [schedule]: isObj(value) ? textOf(value.schedule) : '',
      }
    },
    write: (values, definition) => {
      const chosen = textOf(values[mode])
      if (chosen === 'schedule') return { schedule: textOf(values[schedule]).trim() }
      if (chosen === 'webhook') return { webhook: true }
      if (chosen === 'manual')
        return triggerMode(definition.trigger) === 'manual' ? UNCHANGED : { manual: true }
      return UNCHANGED
    },
  }
}

function outputControl(field: EditorField, current: unknown, ctx: ControlContext): Control {
  if (flatRows(current) === null)
    return readonly(
      field.key,
      field.label,
      answerFields(current) || 'One text field',
      `Fields inside fields, or lists of anything but text, are not edited here. ${YAML_ONLY_HELP}`,
    )
  const name = fieldName(field.key)
  return {
    key: field.key,
    fields: [
      outputFieldsField({
        name,
        label: field.label,
        help: field.help,
        empty: 'None yet, so the answer is one text field.',
        problems: ctx.problems(field.key),
      }),
    ],
    read: (source) => ({ [name]: schemaText(valueAt(source, field.key)) }),
    write: (values) => {
      const text = textOf(values[name])
      if (!text) return null
      try {
        return JSON.parse(text) as unknown
      } catch {
        return UNCHANGED
      }
    },
  }
}

export function fieldControls(field: EditorField, source: Obj, ctx: ControlContext): Control[] {
  const current = valueAt(source, field.key)
  switch (field.control) {
    case 'text':
      return [textControl(field.key, field, ctx, false)]
    case 'multiline':
      return [textControl(field.key, field, ctx, true)]
    case 'text_with_refs':
      return [refControl(field.key, field, ctx, field.key === 'task')]
    case 'number':
      return [numberControl(field.key, field, ctx)]
    case 'toggle':
      return [
        single(
          {
            kind: 'toggle',
            name: fieldName(field.key),
            label: field.label,
            help: field.help,
            problems: ctx.problems(field.key),
          },
          field.key,
          (value) => value === true,
        ),
      ]
    case 'select':
      if (field.key === 'tools') return [toolsControl(field, current, ctx)]
      return [selectControl(field.key, field, field.options ?? [], current, ctx)]
    case 'binding':
      return [bindingControl(field.key, field, field.binding_kinds ?? [], current, ctx)]
    case 'condition':
      return field.key.includes('*')
        ? conditionControls(field, source, ctx)
        : [refControl(field.key, field, ctx, false, true)]
    case 'output_fields':
      return [outputControl(field, current, ctx)]
    case 'approval':
      return [approvalControl(field, source, ctx)]
    case 'service_app':
    case 'service_job':
      return [
        appJobControl(
          field.key,
          field,
          field.control === 'service_app' ? 'app' : 'job',
          source,
          ctx,
        ),
      ]
    case 'job_params':
      return [jobParamsControl(field.key, field, source, ctx)]
    case 'trigger':
      return [triggerControl(field, ctx)]
    case 'data_sources':
      return []
    case 'inputs':
      return inputControls(source, ctx)
    case 'code':
      return [
        single(
          {
            kind: 'code',
            name: fieldName(field.key),
            label: field.label,
            help: field.help,
            required: field.required,
            problems: ctx.problems(field.key),
          },
          field.key,
          textOf,
        ),
      ]
  }
}

function yamlOnlyControls(
  keys: readonly EditorKey[],
  source: Obj,
  definition: Definition,
): Control[] {
  return keys.flatMap((entry) => {
    if (entry.key.startsWith('trigger.')) return []
    const value = valueAt(source, entry.key)
    if (value === undefined) return []
    return [
      readonly(entry.key, entry.label, plainValue(entry.key, value, definition), YAML_ONLY_HELP),
    ]
  })
}

export function stepControls(
  catalogue: EditorCatalogue,
  kind: string,
  body: Obj,
  ctx: ControlContext,
): Control[] {
  const entry = catalogue.kinds[kind]
  if (!entry) return []
  return [
    ...entry.fields.flatMap((field) => fieldControls(field, body, ctx)),
    ...yamlOnlyControls(entry.yaml_only, body, ctx.definition),
  ]
}

export function workflowControls(catalogue: EditorCatalogue, ctx: ControlContext): Control[] {
  const part = catalogue.workflow
  return [
    ...part.fields.flatMap((field) => fieldControls(field, ctx.definition, ctx)),
    ...yamlOnlyControls(part.yaml_only, ctx.definition, ctx.definition),
  ]
}

export interface ControlGroup {
  id: string
  title: string | null
  description?: string
  controls: Control[]
}

const SET_BY_AGNES: ReadonlySet<string> = new Set(['dsl', 'version', 'owner'])

const WORKFLOW_GROUPS: readonly {
  id: string
  title: string
  description?: string
  keys: string[]
}[] = [
  { id: 'about', title: 'About', keys: ['workflow', 'goal', 'description'] },
  { id: 'starts', title: 'Starts', keys: ['trigger'] },
  {
    id: 'limits',
    title: 'Limits',
    description: 'What one run may use, and when the workflow pauses itself.',
    keys: ['budget.usd', 'budget.tokens', 'budget.minutes', 'watch.max_failures'],
  },
]

export function workflowGroups(controls: readonly Control[]): ControlGroup[] {
  const shown = controls.filter((control) => !SET_BY_AGNES.has(control.key))
  const placed = new Set(WORKFLOW_GROUPS.flatMap((group) => group.keys))
  return WORKFLOW_GROUPS.map((group) => ({
    id: group.id,
    title: group.title,
    description: group.description,
    controls: [
      ...group.keys.flatMap((key) => shown.filter((control) => control.key === key)),
      ...(group.id === 'about' ? shown.filter((control) => !placed.has(control.key)) : []),
    ],
  })).filter((group) => group.controls.length > 0)
}

export function stepGroups(
  controls: readonly Control[],
  fields: readonly EditorField[],
): ControlGroup[] {
  const tools = fields.find((field) => field.key === 'tools')
  const own = controls.filter((control) => control.key !== 'tools')
  const used = controls.filter((control) => control.key === 'tools')
  return [
    { id: 'step', title: null, controls: own },
    ...(tools && used.length > 0
      ? [{ id: 'tools', title: tools.label, description: tools.help, controls: used }]
      : []),
  ]
}

export function initialValues(controls: readonly Control[], source: Obj): FormValues {
  return Object.assign({}, ...controls.map((control) => control.read(source))) as FormValues
}

function pick(values: FormValues, control: Control): FormValues {
  const out: FormValues = {}
  for (const field of control.fields) {
    if (field.kind === 'readonly') continue
    out[field.name] = values[field.name] ?? null
  }
  return out
}

function same(a: FormValues, b: FormValues): boolean {
  const names = new Set([...Object.keys(a), ...Object.keys(b)])
  for (const name of names) {
    const left = a[name] ?? null
    const right = b[name] ?? null
    if (left === right) continue
    if ((left === '' || left === false) && right === null) continue
    if (left === null && (right === '' || right === false)) continue
    return false
  }
  return true
}

export interface FieldChange {
  key: string
  value: unknown
}

export function changedFields(
  controls: readonly Control[],
  values: FormValues,
  source: Obj,
  emitted: Map<string, FormValues>,
): FieldChange[] {
  const out: FieldChange[] = []
  for (const control of controls) {
    if (!control.write) continue
    const now = pick(values, control)
    const before = emitted.get(control.key) ?? pick(control.read(source), control)
    if (same(now, before)) continue
    emitted.set(control.key, now)
    const value = control.write(values, source)
    if (value === UNCHANGED) continue
    out.push({ key: control.key, value })
  }
  return out
}

export function fieldKeys(catalogue: EditorCatalogue, kind: string | null): RegExp[] {
  const fields = kind === null ? catalogue.workflow.fields : (catalogue.kinds[kind]?.fields ?? [])
  return fields.map((field) => {
    const key = field.control === 'inputs' ? 'input' : field.key
    const pattern = key
      .split('.')
      .map((part) => (part === '*' ? '\\d+' : part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))
      .join('\\.')
    return new RegExp(`^${pattern}(\\.|$)`)
  })
}
