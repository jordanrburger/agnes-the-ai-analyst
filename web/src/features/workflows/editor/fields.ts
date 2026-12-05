import { Button } from '@keboola/design'
import { createElement, Fragment, type ReactNode } from 'react'
import type { PickerItem } from '../../../patterns'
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
  INSTANCE_AFTER_MIN,
  PERSON_AFTER_MIN,
  defaultSchedule,
  readScheduleValue,
  scheduleTrigger,
  scheduleValue,
} from '../schedule'
import {
  RUN_STARTER,
  answerFields,
  clip,
  humanize,
  isObj,
  list,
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
import { agentToolSystems, type ToolChoice, type ToolGaps, type ToolSystem } from './agentTools'
import { agentDataField, dataLimitField, limitWords } from './AgentDataField'
import {
  DATA_KEY,
  DATA_LIMIT_KEYS,
  agentDataOf,
  countInput,
  dataValue,
  decodeData,
  encodeData,
  hasData,
  type DataSourceChoices,
} from './agentData'
import { formatNumber } from '../../../patterns/numberFormat'
import { toolSystemField } from './ToolSystemHeader'
import {
  bindingOfReference,
  callOf,
  findTool,
  allChoices,
  isToolCall,
  problemNote,
  toolHint,
  toolOptions,
  toolToken,
  toolUnavailable,
  type ConnectionTool,
  type ConnectionToolChoices,
  TOOL_READ,
  TOOL_WRITE,
} from './connectionTools'
import { stepTitles } from './ops'
import { tablesLine, withTable } from './queryTables'
import { flatRows, outputFieldsField, schemaText } from './OutputFields'
import { DEFAULT_MAX_FAILURES } from './defaults'
import { scheduleField } from './ScheduleField'
import { runBudgetOf, stepAgentSlug, type AgentAnswer } from './stepBudget'
import { budgetAmount, stepBudgetField } from './StepBudgetField'
import { menuIcon } from './structure'
import {
  refTextField,
  SCOPE_LOADING,
  SCOPE_UNKNOWN,
  valueGroups,
  type EditScope,
  type ValueGroup,
} from './ValuePicker'
import { currentBrand } from '../../../brand'

export interface Control {
  key: string
  label?: string
  fields: FormField[]
  read: (source: Obj) => FormValues
  write?: (values: FormValues, source: Obj) => unknown
  also?: (values: FormValues, source: Obj) => FieldChange[]
  shown?: (source: Obj) => ShownRow[] | null
}

export interface ShownRow {
  label: string
  value: string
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
  nextRuns?: readonly string[]
  approvalFix?: ApprovalFix
  connectionTools?: ConnectionToolChoices
  toolGaps?: ToolGaps
  agentAnswers?: ReadonlyMap<string, AgentAnswer>
  dataSources?: DataSourceChoices
  pickTable?: () => Promise<PickerItem | null>
  readOnly?: boolean
}

export interface ApprovalFix {
  label: string
  run: () => void
}

export function approvalFixValue(
  definition: Definition,
  body: Obj,
  contract: ContractView | undefined,
): { who: string; value: unknown } | null {
  const people = bindingOptions(definition, ['person']).map((option) =>
    option.value.replace(/^\$bindings\./, ''),
  )
  const who = contract?.sender_binding ?? (people.length === 1 ? people[0] : undefined)
  if (!who || !people.includes(who)) return null
  const stage = `person($bindings.${who})`
  const current = body.approval
  const value =
    typeof current === 'string' && current.startsWith('agent(') ? [current, stage] : stage
  return { who, value }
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
const ANSWER_REQUIRED = 'required'
const STARTER_LABEL = 'Whoever started the run'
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
    const text = typeof value === 'string' && value ? value : ''
    const label =
      kind === 'agent' && text
        ? `${humanize(clip(text, 48))} (${humanize(name).toLowerCase()})`
        : `${humanize(name)}${text ? ` (${clip(text, 48)})` : ''}`
    return [{ value: `$bindings.${name}`, label }]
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

export function plainValue(
  key: string,
  value: unknown,
  definition: Definition,
  source?: Obj,
): string {
  if (key === 'approval') return describeApproval(value)?.title ?? 'No approval'
  if (key.startsWith('trigger.')) return triggerText(definition)
  if (key === 'output_schema' || key.endsWith('.output_schema'))
    return (
      answerFields(value) ||
      (key === 'output_schema' && source && 'agent' in source ? 'None yet' : 'One text field')
    )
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
  const job = textOf(valueAt(source, 'input.job'))
  return paramsControl(
    key,
    base,
    source,
    ctx,
    ctx.appJobs?.jobs.find((entry) => entry.name === job)?.params,
    !job
      ? 'Pick the job first.'
      : 'The job declares no params, or they are still loading; change them in YAML.',
    false,
  )
}

function paramsControl(
  key: string,
  base: { label: string; help: string; required: boolean },
  source: Obj,
  ctx: ControlContext,
  schema: unknown,
  whyNone: string,
  showOthers: boolean,
): Control {
  const current = valueAt(source, key)
  const fields = paramFields(schema)
  if (fields.length === 0 || (current !== undefined && current !== null && !isObj(current))) {
    if (current === undefined || current === null) return { key, fields: [], read: () => ({}) }
    const why =
      fields.length === 0 ? whyNone : 'The params come from one reference; change them in YAML.'
    return readonly(key, base.label, plainValue(key, current, ctx.definition), why)
  }
  const names = new Map(fields.map((field) => [field.name, fieldName(`${key}.${field.name}`)]))
  const nameOf = (field: ParamField) => names.get(field.name) ?? fieldName(`${key}.${field.name}`)
  const held = isObj(current) ? current : {}
  const others = showOthers ? Object.entries(held).filter(([name]) => !names.has(name)) : []
  const own = showOthers ? ctx.problems(key) : NO_PROBLEMS
  return {
    key,
    fields: [
      ...fields.map((field, index) =>
        paramFormField(
          field,
          nameOf(field),
          [...(index === 0 ? own : NO_PROBLEMS), ...ctx.problems(`${key}.${field.name}`)],
          ctx,
        ),
      ),
      ...(others.length > 0
        ? [
            {
              kind: 'readonly',
              name: fieldName(`ro-${key}-others`),
              label: 'Other values',
              value: others
                .map(([name, value]) => `${name}: ${plainValue(name, value, ctx.definition)}`)
                .join('; '),
              help: YAML_ONLY_HELP,
            } satisfies FormField,
          ]
        : []),
    ],
    read: (from) => {
      const value = valueAt(from, key)
      const now = isObj(value) ? value : {}
      return Object.fromEntries(
        fields.map((field) => [nameOf(field), shownText(field, now[field.name])]),
      )
    },
    write: (values, from) => {
      const before = valueAt(from, key)
      const out: Obj = isObj(before)
        ? Object.fromEntries(Object.entries(before).filter(([name]) => !names.has(name)))
        : {}
      const now = isObj(before) ? before : {}
      for (const field of fields) {
        const raw = values[nameOf(field)]
        if (raw === undefined) {
          if (now[field.name] !== undefined) out[field.name] = now[field.name]
          continue
        }
        const text = textOf(raw)
        if (field.name in now && text === shownText(field, now[field.name])) {
          out[field.name] = now[field.name]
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

function actionControl(field: EditorField, source: Obj, ctx: ControlContext): Control {
  const current = str(source.call) || str(source.action)
  const options = field.options ?? []
  if (!current) return selectControl(field.key, field, options, source.call, ctx)
  const contract = ctx.contracts.get(current)
  const title = contract?.title ?? options.find((option) => option.value === current)?.label
  const named = title ?? current
  const text = contract?.service ? `${contract.service} · ${named}` : named
  return {
    key: field.key,
    fields: [
      {
        kind: 'readonly',
        name: fieldName(`ro-${field.key}`),
        label: field.label,
        value: createElement(
          'span',
          { className: 'tw:inline-flex tw:items-center tw:gap-2' },
          menuIcon(contract?.service_icon),
          text,
        ),
        problems: ctx.problems(field.key),
      },
    ],
    read: () => ({}),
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
  const help =
    key === 'watch.max_failures'
      ? `${base.help ? `${base.help} ` : ''}Left empty, it pauses after ${DEFAULT_MAX_FAILURES} in a row, the default.`
      : base.help
  return single(
    {
      kind: 'number',
      name: fieldName(key),
      label: base.label,
      help,
      required: base.required,
      min: limits?.exclusive_minimum ? undefined : (limits?.minimum ?? undefined),
      max: limits?.maximum ?? undefined,
      placeholder:
        key === 'watch.max_failures'
          ? `${DEFAULT_MAX_FAILURES} in a row (default)`
          : key.startsWith('budget.')
            ? 'No limit'
            : undefined,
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

function answerControl(field: EditorField, body: Obj, ctx: ControlContext): Control {
  const control = selectControl(
    field.key,
    field,
    field.options ?? [],
    valueAt(body, field.key),
    ctx,
  )
  const name = fieldName(field.key)
  const chosen = (values: FormValues) => textOf(values[name]) || ANSWER_REQUIRED
  return {
    ...control,
    read: (source) => ({ [name]: textOf(valueAt(source, field.key)) || ANSWER_REQUIRED }),
    write: (values) => (chosen(values) === ANSWER_REQUIRED ? null : chosen(values)),
    also: (values, from) =>
      chosen(values) === 'none'
        ? ['output_schema', 'checks', 'escalate']
            .filter((key) => valueAt(from, key) !== undefined)
            .map((key) => ({ key, value: null }))
        : [],
  }
}

const ESCALATE = 'escalate'
const ESCALATE_HOURS = 'escalate.after_hours'
const ESCALATE_TO = 'escalate.to'
const ESCALATE_MODE = 'escalate.mode'
const NEVER_ESCALATED = 'Never'

function escalateControl(
  hours: EditorField,
  to: EditorField,
  mode: EditorField,
  body: Obj,
  ctx: ControlContext,
): Control {
  const hoursName = fieldName(hours.key)
  const toName = fieldName(to.key)
  const modeName = fieldName(mode.key)
  const kinds = to.binding_kinds ?? []
  const fixed = to.options ?? []
  const modes = mode.options ?? []
  const usualTo = fixed[0]?.value ?? ''
  const usualMode = modes[0]?.value ?? ''
  const filled = (values: FormValues) => numberValue(values[hoursName]) !== null
  const everyone = [...fixed, ...bindingOptions(ctx.definition, kinds)]
  const savedTo = textOf(valueAt(body, to.key))
  const people = everyone.filter(
    (option) => option.value !== textOf(body.human) || option.value === savedTo,
  )
  const labelOf = (options: readonly SelectOption[], value: string) =>
    options.find((option) => option.value === value)?.label ?? value
  return {
    key: ESCALATE,
    shown: (source) => {
      const after = valueAt(source, hours.key)
      if (typeof after !== 'number') return [{ label: hours.label, value: NEVER_ESCALATED }]
      return [
        { label: hours.label, value: String(after) },
        { label: to.label, value: labelOf(everyone, textOf(valueAt(source, to.key)) || usualTo) },
        {
          label: mode.label,
          value: labelOf(modes, textOf(valueAt(source, mode.key)) || usualMode),
        },
      ]
    },
    fields: [
      {
        kind: 'number',
        name: hoursName,
        label: hours.label,
        help: hours.help,
        min: hours.limits?.minimum ?? undefined,
        max: hours.limits?.maximum ?? undefined,
        placeholder: NEVER_ESCALATED,
        problems: ctx.problems(hours.key),
      },
      bindingField({
        name: toName,
        label: to.label,
        help: to.help,
        options: withCurrent(people, savedTo),
        kinds,
        tools: ctx.bindings,
        problems: ctx.problems(to.key),
        visibleWhen: filled,
      }),
      {
        kind: 'select',
        name: modeName,
        label: mode.label,
        help: mode.help,
        options: withCurrent(modes, textOf(valueAt(body, mode.key))),
        problems: ctx.problems(mode.key),
        visibleWhen: filled,
      },
    ],
    read: (source) => {
      const after = valueAt(source, hours.key)
      return {
        [hoursName]: typeof after === 'number' ? after : null,
        [toName]: textOf(valueAt(source, to.key)) || usualTo,
        [modeName]: textOf(valueAt(source, mode.key)) || usualMode,
      }
    },
    write: (values, source) => {
      const after = numberValue(values[hoursName])
      if (after === null) return null
      const chosen = textOf(values[modeName]) || usualMode
      const written = chosen !== usualMode || valueAt(source, mode.key) !== undefined
      return {
        after_hours: after,
        to: textOf(values[toName]) || usualTo,
        ...(written ? { mode: chosen } : {}),
      }
    },
  }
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
      help: sharedHelp(name, base.help, ctx),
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

function humanControl(
  field: EditorField,
  fallback: EditorField | undefined,
  body: Obj,
  ctx: ControlContext,
): Control {
  const name = fieldName(field.key)
  const other = fieldName('fallback')
  const kinds = field.binding_kinds ?? []
  const people = withCurrent(bindingOptions(ctx.definition, kinds), textOf(body.human)).filter(
    (option) => option.value !== RUN_STARTER,
  )
  const fallbacks = [
    { value: OWNER, label: 'The owner' },
    ...withCurrent(bindingOptions(ctx.definition, kinds), textOf(body.fallback)),
  ]
  const fallbackOf = (values: FormValues) => {
    const chosen = textOf(values[other])
    return chosen && chosen !== OWNER ? chosen : null
  }
  return {
    key: field.key,
    fields: [
      bindingField({
        name,
        label: field.label,
        help: sharedHelp(name, noBindingsHelp(field.help, people, !!ctx.bindings), ctx),
        required: field.required,
        options: [{ value: RUN_STARTER, label: STARTER_LABEL }, ...people],
        kinds,
        tools: ctx.bindings,
        problems: ctx.problems(field.key),
      }),
      bindingField({
        name: other,
        label: fallback?.label ?? 'If nobody started the run',
        help: fallback?.help,
        options: fallbacks,
        kinds,
        tools: ctx.bindings,
        problems: ctx.problems('fallback'),
        visibleWhen: (values) => values[name] === RUN_STARTER,
      }),
    ],
    read: (source) => ({ [name]: textOf(source.human), [other]: textOf(source.fallback) || OWNER }),
    write: (values) => textValue(values[name]),
    also: (values, from) => {
      const next = values[name] === RUN_STARTER ? fallbackOf(values) : null
      return (from.fallback ?? null) === next ? [] : [{ key: 'fallback', value: next }]
    },
  }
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

function joinHelp(parts: readonly ReactNode[]): ReactNode {
  return createElement(
    Fragment,
    null,
    ...parts.flatMap((part, index) => (index === 0 ? [part] : [' ', part])),
  )
}

function toolsControl(field: EditorField, current: unknown, ctx: ControlContext): Control {
  const options = field.options ?? []
  const chosen = list(current).filter((item): item is string => typeof item === 'string')
  const systems = agentToolSystems(options, ctx.contracts, ctx.toolGaps, ctx.connectionTools)
  const all = systems.flatMap((system) => system.choices)
  const known = new Set(all.map((choice) => choice.value))
  const nameOf = (choice: ToolChoice): string =>
    choice.optionIndex === null
      ? fieldName(`${field.key}-connection-${choice.value}`)
      : fieldName(`${field.key}-${choice.optionIndex}`)
  const shown = (system: ToolSystem): ToolChoice[] =>
    system.gap?.blocking
      ? system.choices.filter((choice) => chosen.includes(choice.value))
      : system.choices
  const headers = (system: ToolSystem): FormField[] => {
    if (system.label === null || (!system.note && !system.gap)) {
      return system.label === null
        ? []
        : [
            toolSystemField({
              name: fieldName(`ro-${field.key}-${system.id}`),
              label: system.label,
              icon: system.icon,
              note: null,
              fixes: [],
              held: [],
            }),
          ]
    }
    const provider = system.provider
    const canAdd = provider !== null && creatableKinds(['connection'], ctx.bindings).length > 0
    return [
      toolSystemField({
        name: fieldName(`ro-${field.key}-${system.id}`),
        label: system.label,
        icon: system.icon,
        note: system.note,
        fixes: system.gap?.fixes ?? [],
        held: system.gap?.blocking
          ? system.choices.filter((choice) => !chosen.includes(choice.value)).map((c) => c.label)
          : [],
        muted: system.gap?.blocking === true,
        addBinding:
          canAdd && ctx.bindings
            ? () => ctx.bindings?.create(['connection'], () => {}, provider)
            : undefined,
      }),
    ]
  }
  if (all.length === 0) {
    return {
      key: field.key,
      label: field.label,
      fields: [
        {
          kind: 'readonly',
          name: fieldName(`ro-${field.key}`),
          label: 'May use',
          value: chosen.length > 0 ? 'Only tools of a connection' : 'None',
          help: `This ${currentBrand().full} offers no read-only tools to choose from.`,
        },
        ...systems.flatMap(headers),
        ...connectionTools(chosen, known),
      ],
      read: () => ({}),
    }
  }
  const problems = ctx.problems(field.key)
  let first = true
  return {
    key: field.key,
    label: field.label,
    fields: [
      ...systems.flatMap((system) => [
        ...headers(system),
        ...shown(system).map((choice): FormField => {
          const marked = first
          first = false
          return {
            kind: 'toggle',
            name: nameOf(choice),
            label: choice.label,
            help: choice.help,
            problems: marked ? problems : NO_PROBLEMS,
          }
        }),
      ]),
      ...connectionTools(chosen, known),
    ],
    read: (source) => {
      const held = list(valueAt(source, field.key))
      return Object.fromEntries(all.map((choice) => [nameOf(choice), held.includes(choice.value)]))
    },
    write: (values, source) => {
      const kept = list(valueAt(source, field.key)).filter(
        (item) => typeof item !== 'string' || !known.has(item),
      )
      const picked = all
        .filter((choice) => values[nameOf(choice)] === true)
        .map((choice) => choice.value)
      const next = [...kept, ...picked]
      return next.length > 0 ? next : null
    },
  }
}

const DATA_FIELD_LABEL = 'Tables and collections'

function limitOf(field: EditorField): number | null {
  return field.limits?.maximum ?? null
}

function limitChanges(
  values: FormValues,
  source: Obj,
  limits: readonly EditorField[],
): FieldChange[] {
  const empty = !hasData(decodeData(textOf(values[fieldName(DATA_KEY)])))
  return limits.flatMap((field): FieldChange[] => {
    const before = valueAt(source, field.key)
    if (empty) return before === undefined ? [] : [{ key: field.key, value: null }]
    const raw = values[fieldName(field.key)]
    if (raw === undefined) return []
    const count = countInput(textOf(raw))
    const max = limitOf(field)
    if (count === 'invalid' || (count !== null && max !== null && count > max)) return []
    return (count ?? undefined) === before ? [] : [{ key: field.key, value: count }]
  })
}

function dataControl(
  field: EditorField,
  source: Obj,
  ctx: ControlContext,
  limits: readonly EditorField[],
): Control {
  const name = fieldName(field.key)
  const current = agentDataOf(valueAt(source, field.key))
  const header = toolSystemField({
    name: fieldName(`ro-${field.key}-system`),
    label: field.label,
    icon: 'data',
    note: null,
    fixes: [],
    held: [],
  })
  if (current === null)
    return {
      key: field.key,
      fields: [
        header,
        {
          kind: 'readonly',
          name: fieldName(`ro-${field.key}`),
          label: DATA_FIELD_LABEL,
          value: plainValue(field.key, valueAt(source, field.key), ctx.definition),
          help: `Written in a shape the diagram does not edit. ${YAML_ONLY_HELP}`,
          problems: ctx.problems(field.key),
        },
      ],
      read: () => ({}),
    }
  if (ctx.readOnly)
    return {
      key: field.key,
      fields: [
        header,
        agentDataField({
          name,
          label: DATA_FIELD_LABEL,
          definition: ctx.definition,
          choices: ctx.dataSources,
          fixed: current,
        }),
      ],
      read: () => ({}),
    }
  return {
    key: field.key,
    fields: [
      header,
      agentDataField({
        name,
        label: DATA_FIELD_LABEL,
        help: field.help,
        problems: ctx.problems(field.key),
        definition: ctx.definition,
        choices: ctx.dataSources,
        tools: ctx.bindings,
      }),
    ],
    read: (from) => ({
      [name]: encodeData(agentDataOf(valueAt(from, field.key)) ?? { tables: [], collections: [] }),
    }),
    write: (values) => dataValue(decodeData(textOf(values[name]))),
    also: (values, from) => limitChanges(values, from, limits),
  }
}

function dataLimitControl(field: EditorField, source: Obj, ctx: ControlContext): Control[] {
  const name = fieldName(field.key)
  const fallback = field.default ?? null
  const max = limitOf(field)
  const current = valueAt(source, field.key)
  if (ctx.readOnly) {
    if (!hasData(agentDataOf(valueAt(source, DATA_KEY)) ?? { tables: [], collections: [] }))
      return []
    return [
      readonly(
        field.key,
        field.label,
        typeof current === 'number' ? formatNumber(current) : (limitWords(fallback) ?? '—'),
      ),
    ]
  }
  const dataName = fieldName(DATA_KEY)
  return [
    {
      key: field.key,
      fields: [
        dataLimitField({
          name,
          label: field.label,
          help: field.help,
          problems: ctx.problems(field.key),
          fallback,
          max,
          visibleWhen: (values) => hasData(decodeData(textOf(values[dataName]))),
        }),
      ],
      read: (from) => {
        const value = valueAt(from, field.key)
        return { [name]: typeof value === 'number' ? String(value) : '' }
      },
      write: (values) => {
        const count = countInput(textOf(values[name]))
        if (count === 'invalid' || (count !== null && max !== null && count > max)) return UNCHANGED
        return count
      },
    },
  ]
}

function pickedToolToken(source: Obj, ctx: ControlContext): string | null {
  if (!isToolCall(source.call)) return null
  const binding = bindingOfReference(valueAt(source, 'input.connection'))
  const name = textOf(valueAt(source, 'input.tool'))
  return binding && findTool(ctx.connectionTools, binding, name) ? toolToken(binding, name) : null
}

function callControl(
  field: EditorField,
  current: unknown,
  source: Obj,
  ctx: ControlContext,
): Control {
  const name = fieldName(field.key)
  const extra = toolOptions(ctx.connectionTools)
  const lookup = new Map<string, { binding: string; tool: ConnectionTool }>()
  for (const choice of ctx.connectionTools?.values() ?? [])
    for (const tool of choice.tools)
      lookup.set(toolToken(choice.binding, tool.name), { binding: choice.binding, tool })
  const shown = pickedToolToken(source, ctx) ?? textOf(current)
  const options = withCurrent([...(field.options ?? []), ...extra], shown)
  const choices = allChoices(ctx.connectionTools)
  const notes = choices.flatMap((choice) =>
    choice.state === 'loading' ? [] : [problemNote(choice)].filter(Boolean),
  )
  const help = notes.length === 0 ? field.help : joinHelp([field.help, ...notes])
  return {
    key: field.key,
    fields: [
      {
        kind: 'select',
        name,
        label: field.label,
        help,
        required: field.required,
        options,
        loading: choices.some((choice) => choice.state === 'loading'),
        problems: ctx.problems(field.key),
      },
    ],
    read: (from) => ({ [name]: pickedToolToken(from, ctx) ?? textOf(valueAt(from, field.key)) }),
    write: (values) => {
      const hit = lookup.get(textOf(values[name]))
      return hit ? callOf(hit.tool) : textValue(values[name])
    },
    also: (values, from) => {
      const hit = lookup.get(textOf(values[name]))
      if (!hit) return []
      const reference = `$bindings.${hit.binding}`
      const same =
        valueAt(from, 'input.connection') === reference &&
        valueAt(from, 'input.tool') === hit.tool.name
      return [
        { key: 'input.connection', value: reference },
        { key: 'input.tool', value: hit.tool.name },
        ...(same || valueAt(from, 'input.arguments') === undefined
          ? []
          : [{ key: 'input.arguments', value: null }]),
      ]
    },
  }
}

function connectionToolControl(
  key: string,
  base: { label: string; help: string; required: boolean },
  source: Obj,
  ctx: ControlContext,
): Control {
  const binding = bindingOfReference(valueAt(source, 'input.connection'))
  const choice = binding ? ctx.connectionTools?.get(binding) : undefined
  if (!choice) return refControl(key, base, ctx, true)
  const name = fieldName(key)
  const current = textOf(valueAt(source, key))
  if (choice.state === 'loading')
    return single(
      {
        kind: 'select',
        name,
        label: base.label,
        help: base.help,
        required: base.required,
        options: withCurrent([], current),
        loading: true,
        problems: ctx.problems(key),
      },
      key,
      textOf,
    )
  const problem = problemNote(choice)
  if (problem) {
    const typed = refControl(key, base, ctx, true)
    return {
      ...typed,
      fields: typed.fields.map((field) =>
        field.kind === 'readonly' ? field : { ...field, help: joinHelp([base.help, problem]) },
      ),
    }
  }
  const options = withCurrent(
    choice.tools.map((tool) => ({
      value: tool.name,
      label: tool.name,
      hint: toolHint(tool),
      unavailable: toolUnavailable(tool),
    })),
    current,
  )
  const known = new Map(choice.tools.map((tool) => [tool.name, tool]))
  return {
    key,
    fields: [
      {
        kind: 'select',
        name,
        label: base.label,
        help: (values: FormValues) => {
          const tool = known.get(textOf(values[name]))
          const about = tool
            ? tool.readOnly
              ? 'It only reads, so the step reads.'
              : 'An admin has not marked it read-only, so the step changes something and needs an approval.'
            : null
          return [base.help, tool?.description, about].filter(Boolean).join(' ')
        },
        required: base.required,
        options,
        problems: ctx.problems(key),
      },
    ],
    read: (from) => ({ [name]: textOf(valueAt(from, key)) }),
    write: (values) => textValue(values[name]),
    also: (values, from) => {
      const tool = known.get(textOf(values[name]))
      if (!tool) return []
      const call = callOf(tool)
      return [
        ...(from.call === call ? [] : [{ key: 'call', value: call }]),
        ...(valueAt(from, 'input.arguments') === undefined || valueAt(from, key) === tool.name
          ? []
          : [{ key: 'input.arguments', value: null }]),
      ]
    },
  }
}

function toolArgumentsControl(
  key: string,
  base: { label: string; help: string; required: boolean },
  source: Obj,
  ctx: ControlContext,
): Control {
  const binding = bindingOfReference(valueAt(source, 'input.connection'))
  const tool = findTool(ctx.connectionTools, binding, textOf(valueAt(source, 'input.tool')))
  return paramsControl(
    key,
    base,
    source,
    ctx,
    tool?.schema,
    tool
      ? 'The tool declares no arguments the diagram draws; change them in YAML.'
      : 'The tool is not listed, or its tools are still loading; change the arguments in YAML.',
    true,
  )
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

function sqlControl(key: string, input: ContractInput, ctx: ControlContext): Control {
  const name = fieldName(key)
  const { pickTable, dataSources } = ctx
  const control = single(
    {
      kind: 'code',
      name,
      label: input.label,
      help: input.help,
      required: input.required,
      mode: 'text/x-sql',
      problems: ctx.problems(key),
      tools:
        pickTable && !ctx.readOnly
          ? [
              {
                label: 'Insert a table…',
                run: async (sql: string) => {
                  const picked = await pickTable()
                  if (!picked) return
                  return withTable(sql, dataSources?.queryNames.get(picked.id) ?? picked.id)
                },
              },
            ]
          : undefined,
    },
    key,
    textOf,
  )
  if (!dataSources || ctx.readOnly) return control
  return {
    ...control,
    fields: [
      ...control.fields,
      {
        kind: 'readonly',
        name: fieldName(`ro-${key}-tables`),
        label: 'Tables it reads',
        value: (values: FormValues) => tablesLine(textOf(values[name]), dataSources) ?? '—',
      },
    ],
  }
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
  if (contract.name === TOOL_READ || contract.name === TOOL_WRITE) {
    if (input.name === 'tool') return connectionToolControl(key, base, source, ctx)
    if (input.name === 'arguments') return toolArgumentsControl(key, base, source, ctx)
  }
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
      return sqlControl(key, input, ctx)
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

function approvalHelp(text: string, fix: ApprovalFix | undefined): ReactNode {
  if (!fix) return text
  return createElement(
    'span',
    { className: 'tw:flex tw:flex-col tw:items-start tw:gap-2' },
    text,
    createElement(
      Button,
      { type: 'button', variant: 'secondary', size: 'small', onClick: fix.run },
      fix.label,
    ),
  )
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
        help: approvalHelp(
          parsed.mode === '' ? `${field.help} Not chosen yet.` : field.help,
          ctx.problems(field.key).length > 0 ? ctx.approvalFix : undefined,
        ),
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
  const atSchedule = [
    ...ctx.problems(`${field.key}.schedule`),
    ...ctx.problems(`${field.key}.timezone`),
  ]
  const problems = ctx.problems(field.key).filter((text) => !atSchedule.includes(text))
  const budget = isObj(ctx.definition.budget) ? ctx.definition.budget : {}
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
      scheduleField({
        name: schedule,
        label: 'Schedule',
        problems: atSchedule.length > 0 ? atSchedule : NO_PROBLEMS,
        visibleWhen: (values) => values[mode] === 'schedule',
        nextRuns: ctx.nextRuns,
        hasTimeLimit: typeof budget.minutes === 'number' && budget.minutes > 0,
        afterMin: ctx.instance ? INSTANCE_AFTER_MIN : PERSON_AFTER_MIN,
      }),
    ],
    read: (definition) => {
      const value = definition.trigger
      return {
        [mode]: triggerMode(value) ?? 'manual',
        [schedule]:
          isObj(value) && typeof value.schedule === 'string'
            ? scheduleValue({ schedule: value.schedule, timezone: textOf(value.timezone) })
            : '',
      }
    },
    write: (values, definition) => {
      const chosen = textOf(values[mode])
      if (chosen === 'schedule')
        return scheduleTrigger(readScheduleValue(textOf(values[schedule])) ?? defaultSchedule())
      if (chosen === 'webhook') return { webhook: true }
      if (chosen === 'manual')
        return triggerMode(definition.trigger) === 'manual' ? UNCHANGED : { manual: true }
      return UNCHANGED
    },
  }
}

const NO_ANSWER_FIELDS = {
  agent: 'None yet. Add at least one: an agent step says what it answers with.',
  other: 'None yet, so the answer is one text field.',
}

function outputControl(
  field: EditorField,
  current: unknown,
  source: Obj,
  ctx: ControlContext,
): Control {
  const agent = 'agent' in source
  if (flatRows(current) === null)
    return readonly(
      field.key,
      field.label,
      answerFields(current) || (agent ? 'None yet' : 'One text field'),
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
        empty: agent ? NO_ANSWER_FIELDS.agent : NO_ANSWER_FIELDS.other,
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
      if (field.key === 'call')
        return [
          str(source.call) || str(source.action)
            ? actionControl(field, source, ctx)
            : callControl(field, current, source, ctx),
        ]
      return [selectControl(field.key, field, field.options ?? [], current, ctx)]
    case 'binding':
      return [bindingControl(field.key, field, field.binding_kinds ?? [], current, ctx)]
    case 'condition':
      return field.key.includes('*')
        ? conditionControls(field, source, ctx)
        : [refControl(field.key, field, ctx, false, true)]
    case 'output_fields':
      return [outputControl(field, current, source, ctx)]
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
      return [dataControl(field, source, ctx, [])]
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
  const fields: readonly EditorField[] = entry.fields
  const withData = kind === 'agent' && fields.some((field) => field.control === 'data_sources')
  const limits = withData ? fields.filter((field) => DATA_LIMIT_KEYS.includes(field.key)) : []
  return [
    ...fields.flatMap((field) => {
      if (kind === 'agent' && field.key === 'budget.usd' && field.control === 'number')
        return [stepBudgetControl(field, body, ctx)]
      if (withData && field.control === 'data_sources')
        return [dataControl(field, body, ctx, limits)]
      if (limits.includes(field)) return dataLimitControl(field, body, ctx)
      if (kind === 'human' && field.key === 'human')
        return [
          humanControl(
            field,
            fields.find((other) => other.key === 'fallback'),
            body,
            ctx,
          ),
        ]
      if (kind === 'human' && field.key === 'fallback') return []
      if (kind === 'human' && field.key === 'output_schema' && body.answer === 'none') return []
      if (kind === 'human' && field.key === 'answer') return [answerControl(field, body, ctx)]
      if (kind === 'human' && field.key.startsWith(`${ESCALATE}.`)) {
        const to = fields.find((other) => other.key === ESCALATE_TO)
        const mode = fields.find((other) => other.key === ESCALATE_MODE)
        if (!to || !mode) return fieldControls(field, body, ctx)
        if (field.key !== ESCALATE_HOURS || body.answer === 'none') return []
        return [escalateControl(field, to, mode, body, ctx)]
      }
      return fieldControls(field, body, ctx)
    }),
    ...yamlOnlyControls(entry.yaml_only, body, ctx.definition),
  ]
}

function stepBudgetControl(field: EditorField, body: Obj, ctx: ControlContext): Control {
  const slug = stepAgentSlug(body, ctx.definition)
  const name = fieldName(field.key)
  return {
    key: field.key,
    fields: [
      stepBudgetField({
        name,
        label: field.label,
        help: field.help,
        problems: ctx.problems(field.key),
        context: {
          runUsd: runBudgetOf(ctx.definition),
          defaultUsd: field.default ?? null,
          answer: slug ? ctx.agentAnswers?.get(slug) : undefined,
        },
      }),
    ],
    read: (source) => {
      const value = valueAt(source, field.key)
      return { [name]: typeof value === 'number' ? String(value) : '' }
    },
    write: (values) => {
      const amount = budgetAmount(String(values[name] ?? ''))
      return amount === 'invalid' ? UNCHANGED : amount
    },
  }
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

export const LIMIT_KEYS = ['budget.usd', 'budget.tokens', 'budget.minutes', 'watch.max_failures']

export const isStartKey = (key: string): boolean => key === 'trigger' || key.startsWith('trigger.')

export type WorkflowPart = 'start' | 'settings'

const SETTINGS_GROUPS: readonly {
  id: string
  title: string
  description?: string
  keys: string[]
}[] = [
  { id: 'about', title: 'About', keys: ['goal', 'description', 'workflow'] },
  {
    id: 'limits',
    title: 'Limits',
    description: 'What one run may use, and when the workflow pauses itself.',
    keys: LIMIT_KEYS,
  },
]

export function workflowGroups(controls: readonly Control[], part: WorkflowPart): ControlGroup[] {
  const shown = controls.filter((control) => !SET_BY_AGNES.has(control.key))
  if (part === 'start') {
    const trigger = shown.filter((control) => isStartKey(control.key))
    return trigger.length > 0 ? [{ id: 'starts', title: null, controls: trigger }] : []
  }
  const placed = new Set(SETTINGS_GROUPS.flatMap((group) => group.keys))
  return SETTINGS_GROUPS.map((group) => ({
    id: group.id,
    title: group.title,
    description: group.description,
    controls: [
      ...group.keys.flatMap((key) => shown.filter((control) => control.key === key)),
      ...(group.id === 'about'
        ? shown.filter((control) => !placed.has(control.key) && !isStartKey(control.key))
        : []),
    ],
  })).filter((group) => group.controls.length > 0)
}

export function stepGroups(
  controls: readonly Control[],
  fields: readonly EditorField[],
): ControlGroup[] {
  const tools =
    fields.find((field) => field.key === 'tools') ??
    fields.find((field) => field.control === 'data_sources')
  const grouped = new Set(['tools', ...(tools ? [DATA_KEY, ...DATA_LIMIT_KEYS] : [])])
  const own = controls.filter((control) => !grouped.has(control.key))
  const used = controls.filter((control) => grouped.has(control.key))
  return [
    { id: 'step', title: null, controls: own },
    ...(tools && used.length > 0
      ? [
          {
            id: 'tools',
            title: tools.label,
            description: tools.help,
            controls: used.map((control) => ({
              ...control,
              fields: control.fields.map((field) =>
                field.label === tools.label ? { ...field, label: 'Tools' } : field,
              ),
            })),
          },
        ]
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
  also?: FieldChange[]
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
    const also = control.also?.(values, source) ?? []
    out.push(also.length > 0 ? { key: control.key, value, also } : { key: control.key, value })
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
