import type { ActionTool } from '../agent-settings/moreApi'
import { pluralize } from '../../patterns/pluralize'

export type Scalar = string | number | boolean
export type ArgKind = 'enum' | 'string' | 'integer' | 'number' | 'boolean'
export type Policy = Record<string, Record<string, unknown>>

export interface Arg {
  name: string
  kind: ArgKind | null
  options: Scalar[]
  type: string
  description: string
}

export interface Draft {
  mode: 'none' | 'fixed' | 'allowed'
  fixed: string
  allowed: string[]
}

export interface ToolModel {
  tool: ActionTool
  args: Arg[]
  drafts: Record<string, Draft>
  kept: Record<string, unknown>
}

export interface PolicyView {
  models: ToolModel[]
  on: Record<string, boolean>
  orphans: string[]
}

export const FILTER_FROM = 6

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const isScalar = (value: unknown): value is Scalar =>
  typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean'

const SCALAR_TYPES = ['string', 'integer', 'number', 'boolean'] as const
const scalarTypeOf = (value: unknown): Exclude<ArgKind, 'enum'> | null =>
  SCALAR_TYPES.find((type) => type === value) ?? null

function argOf(name: string, spec: unknown): Arg {
  const row = isRecord(spec) ? spec : {}
  const type = typeof row.type === 'string' ? row.type : ''
  const description = typeof row.description === 'string' ? row.description : ''
  const options = Array.isArray(row.enum) ? row.enum : []
  if (options.length && options.every(isScalar) && (!type || scalarTypeOf(type)))
    return { name, kind: 'enum', options: options.filter(isScalar), type, description }
  return { name, kind: scalarTypeOf(type), options: [], type, description }
}

function fits(arg: Arg, value: unknown): boolean {
  if (arg.kind === 'enum') return arg.options.some((option) => option === value)
  if (arg.kind === 'string') return typeof value === 'string'
  if (arg.kind === 'boolean') return typeof value === 'boolean'
  if (arg.kind === 'integer') return typeof value === 'number' && Number.isSafeInteger(value)
  return typeof value === 'number' && (!Number.isInteger(value) || Number.isSafeInteger(value))
}

const encode = (arg: Arg, value: unknown): string =>
  arg.kind === 'enum' ? String(arg.options.indexOf(isScalar(value) ? value : '')) : String(value)

function ruleDraft(arg: Arg, rule: unknown): Draft | null {
  if (!isRecord(rule)) return null
  if ('fixed' in rule)
    return fits(arg, rule.fixed)
      ? { mode: 'fixed', fixed: encode(arg, rule.fixed), allowed: [] }
      : null
  if (Array.isArray(rule.allowed) && rule.allowed.every((value) => fits(arg, value)))
    return { mode: 'allowed', fixed: '', allowed: rule.allowed.map((value) => encode(arg, value)) }
  return null
}

const NONE: Draft = { mode: 'none', fixed: '', allowed: [] }

export function buildTool(tool: ActionTool, saved: Record<string, unknown> | undefined): ToolModel {
  const props = isRecord(tool.input_schema?.properties) ? tool.input_schema.properties : null
  const rules = saved ?? {}
  const args = props
    ? Object.keys(props)
        .sort()
        .map((name) => argOf(name, props[name]))
    : []
  const drafts: Record<string, Draft> = {}
  const kept: Record<string, unknown> = {}
  for (const arg of args) {
    if (!arg.kind) continue
    const rule = rules[arg.name]
    const draft = rule === undefined ? null : ruleDraft(arg, rule)
    drafts[arg.name] = draft ?? NONE
    if (rule !== undefined && !draft) kept[arg.name] = rule
  }
  for (const [name, rule] of Object.entries(rules))
    if (!drafts[name] && !(name in kept)) kept[name] = rule
  return { tool, args, drafts, kept }
}

export function buildView(policy: Policy, tools: readonly ActionTool[]): PolicyView {
  const ids = new Set(tools.map((tool) => tool.tool_id))
  return {
    models: tools.map((tool) => buildTool(tool, policy[tool.tool_id])),
    on: Object.fromEntries(Object.keys(policy).map((id) => [id, true])),
    orphans: Object.keys(policy)
      .filter((id) => !ids.has(id))
      .sort(),
  }
}

export function parsePolicy(raw: unknown): Policy {
  if (!isRecord(raw)) return {}
  const out: Policy = {}
  for (const [id, rules] of Object.entries(raw)) out[id] = isRecord(rules) ? rules : {}
  return out
}

export const parseWarnings = (raw: unknown): string[] =>
  Array.isArray(raw) ? raw.filter((item): item is string => typeof item === 'string') : []

function typed(arg: Arg, raw: string): Scalar {
  if (arg.kind === 'boolean') return raw === 'true'
  if (arg.kind === 'string') return raw
  if (arg.kind === 'integer' || arg.kind === 'number') {
    const n = Number(raw)
    if (raw.trim() === '' || !Number.isFinite(n) || (arg.kind === 'integer' && Math.floor(n) !== n))
      throw new Error(`${arg.name}: enter a ${arg.kind === 'integer' ? 'whole number' : 'number'}`)
    return n
  }
  const index = Number(raw)
  const option = Number.isInteger(index) ? arg.options[index] : undefined
  if (option === undefined) throw new Error(`${arg.name}: choose one of the listed values`)
  return option
}

export function compose(
  view: PolicyView,
  saved: Policy,
): { policy: Policy; error?: never } | { error: string; policy?: never } {
  const byId = new Map(view.models.map((model) => [model.tool.tool_id, model]))
  const policy: Policy = {}
  try {
    for (const [id, on] of Object.entries(view.on)) {
      if (!on) continue
      const model = byId.get(id)
      if (!model) {
        policy[id] = saved[id] ?? {}
        continue
      }
      const rules: Record<string, unknown> = {}
      for (const [name, rule] of Object.entries(model.kept)) {
        const draft = model.drafts[name]
        if (!draft || draft.mode === 'none') rules[name] = rule
      }
      for (const arg of model.args) {
        const draft = model.drafts[arg.name]
        if (!draft || draft.mode === 'none') continue
        if (draft.mode === 'fixed') {
          if (draft.fixed === '' && arg.kind !== 'boolean')
            throw new Error(`${model.tool.name} / ${arg.name}: enter the value`)
          rules[arg.name] = { fixed: typed(arg, draft.fixed) }
          continue
        }
        const lines =
          arg.kind === 'enum' || arg.kind === 'boolean'
            ? draft.allowed
            : draft.allowed.filter((line) => line.trim() !== '')
        if (!lines.length)
          throw new Error(`${model.tool.name} / ${arg.name}: give at least one allowed value`)
        rules[arg.name] = { allowed: lines.map((line) => typed(arg, line)) }
      }
      policy[id] = rules
    }
  } catch (failure) {
    return { error: failure instanceof Error ? failure.message : String(failure) }
  }
  return { policy }
}

function stable(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stable).join(',')}]`
  if (isRecord(value))
    return `{${Object.keys(value)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${stable(value[key])}`)
      .join(',')}}`
  return JSON.stringify(value) ?? 'null'
}

export const viewShape = (view: PolicyView): string =>
  stable({
    on: Object.keys(view.on)
      .filter((id) => view.on[id])
      .sort(),
    models: view.models
      .filter((model) => view.on[model.tool.tool_id])
      .map((model) => ({ id: model.tool.tool_id, drafts: model.drafts, kept: model.kept })),
  })

export function carryDrafts(previous: PolicyView, next: PolicyView, saved: Policy): PolicyView {
  const old = new Map(previous.models.map((model) => [model.tool.tool_id, model]))
  const ids = new Set(next.models.map((model) => model.tool.tool_id))
  return {
    ...next,
    models: next.models.map((model) => {
      const before = old.get(model.tool.tool_id)
      if (!before) return model
      const drafts = { ...model.drafts }
      for (const name of Object.keys(drafts)) {
        const kept = before.drafts[name]
        if (kept) drafts[name] = kept
      }
      const kept = Object.fromEntries(
        Object.entries(model.kept).filter(([name]) => name in before.kept),
      )
      return { ...model, drafts, kept }
    }),
    on: Object.fromEntries(
      Object.entries(previous.on).filter(([id, on]) => on && (ids.has(id) || id in saved)),
    ),
  }
}

export const policySummary = (view: PolicyView | null, failed: boolean): string => {
  if (failed) return 'Unavailable'
  if (!view) return '…'
  const n = Object.values(view.on).filter(Boolean).length
  return n ? pluralize(n, 'tool') : 'Off'
}

export interface PolicyLoss {
  keptCount: number
  lostCount: number
  lostNames: string[]
}

export function policyLoss(view: PolicyView, saved: Record<string, unknown>): PolicyLoss | null {
  const keptCount = Object.values(view.on).filter(Boolean).length
  if (!keptCount) return null
  const limited = Object.keys(saved).length > 0
  const lost = view.models.filter(
    (model) =>
      !model.tool.mutating &&
      !view.on[model.tool.tool_id] &&
      (!limited || model.tool.tool_id in saved),
  )
  if (!lost.length) return null
  return { keptCount, lostCount: lost.length, lostNames: lost.map((model) => model.tool.name) }
}

export function updateModel(
  view: PolicyView,
  toolId: string,
  change: (model: ToolModel) => ToolModel,
): PolicyView {
  return {
    ...view,
    models: view.models.map((model) => (model.tool.tool_id === toolId ? change(model) : model)),
  }
}

export function setMode(model: ToolModel, arg: Arg, mode: Draft['mode']): ToolModel {
  const draft = model.drafts[arg.name] ?? NONE
  const fixed =
    mode === 'fixed' && draft.fixed === '' && (arg.kind === 'boolean' || arg.kind === 'enum')
      ? arg.kind === 'boolean'
        ? 'true'
        : '0'
      : draft.fixed
  return { ...model, drafts: { ...model.drafts, [arg.name]: { ...draft, mode, fixed } } }
}

export const setDraft = (model: ToolModel, name: string, patch: Partial<Draft>): ToolModel => ({
  ...model,
  drafts: { ...model.drafts, [name]: { ...(model.drafts[name] ?? NONE), ...patch } },
})

export function dropKept(model: ToolModel, name: string): ToolModel {
  const kept = { ...model.kept }
  delete kept[name]
  return { ...model, kept }
}

export const kindHint = (arg: Arg): string =>
  arg.kind === 'enum' ? 'one of a fixed list' : arg.kind || arg.type || 'any'

export const optionLabel = (value: Scalar): string =>
  typeof value === 'string' ? JSON.stringify(value) : String(value)

export const ACTION_POLICY_MESSAGES: Record<string, string> = {
  requires_postgres_backend:
    'Action policies need the Postgres app-state backend, which this instance does not run.',
  unknown_action_tool: 'One of the tools is no longer available. Reload the page and pick again.',
}
