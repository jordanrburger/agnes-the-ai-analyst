import type { ExclusiveFacet } from '../../patterns'
import type {
  ApprovalBlock,
  ApprovalFinding,
  ApprovalPreview,
  ContractFields,
  OwnerFacet,
  StateFacet,
} from './types'

export const OWNER_FACET: ExclusiveFacet = {
  key: 'owner',
  label: 'Filter by owner',
  options: [
    { value: 'mine', label: 'Mine' },
    { value: 'all', label: 'All readable' },
  ],
  defaultValue: 'mine',
}

export function stateFacet(isAdmin: boolean): ExclusiveFacet {
  return {
    key: 'state',
    label: 'Filter by approval state',
    options: [
      { value: 'all', label: 'All' },
      { value: 'attention', label: 'Needs attention' },
      { value: 'approved', label: 'Approved' },
      { value: 'lapsed', label: 'Lapsed' },
      { value: 'none', label: 'Not approved' },
      ...(isAdmin ? [{ value: 'unassigned', label: 'Unassigned' }] : []),
    ],
    defaultValue: 'all',
  }
}

export const DEFAULT_OWNER: OwnerFacet = 'mine'
export const DEFAULT_STATE: StateFacet = 'all'

export const GRAINS = ['day', 'week', 'month'] as const

export const AGE_PRESETS = [
  { value: 3600, label: '1 hour' },
  { value: 21600, label: '6 hours' },
  { value: 86400, label: '24 hours' },
  { value: 604800, label: '7 days' },
] as const

export const DEFAULT_MAX_AGE_S = 86400

export function ageItems(current: number): { value: string; label: string }[] {
  const items = AGE_PRESETS.map((p) => ({ value: String(p.value), label: p.label }))
  if (AGE_PRESETS.some((p) => p.value === current)) return items
  return [...items, { value: String(current), label: `Current value (${current} s)` }]
}

export function ageLabel(seconds: number | null | undefined): string {
  if (seconds == null) return ''
  return AGE_PRESETS.find((p) => p.value === seconds)?.label ?? `${seconds} s`
}

export type StateTone = 'green' | 'amber-inverse' | 'gray-inverse' | 'red'

export function stateBadge(state: string): { label: string; color: StateTone } {
  if (state === 'approved') return { label: 'Approved', color: 'green' }
  if (state === 'lapsed') return { label: 'Lapsed', color: 'amber-inverse' }
  if (state === 'unavailable') return { label: 'Unavailable', color: 'red' }
  return { label: 'Not approved', color: 'gray-inverse' }
}

export function fmtTime(value: string | null | undefined): string {
  if (!value) return ''
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString()
}

export function approverLabel(block: ApprovalBlock): string {
  if (!block.approved_by) return ''
  if (block.admin_override) return 'An admin, on the owner’s behalf'
  if (block.owner && block.owner.user_id === block.approved_by) {
    return block.owner.email ?? block.approved_by
  }
  return block.approved_by
}

export function asContractFields(
  raw: Record<string, unknown> | null | undefined,
): ContractFields | null {
  if (!raw) return null
  const strings = (value: unknown) =>
    Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : []
  return {
    time_column: typeof raw.time_column === 'string' ? raw.time_column : '',
    required_predicates: strings(raw.required_predicates),
    dimensions: strings(raw.dimensions),
    grains: strings(raw.grains),
  }
}

export function contractAggregate(raw: Record<string, unknown> | null | undefined): string {
  return raw && typeof raw.aggregate === 'string' ? raw.aggregate : ''
}

export function contractTable(raw: Record<string, unknown> | null | undefined): string {
  return raw && typeof raw.table === 'string' ? raw.table : ''
}

const sameSet = (a: readonly string[], b: readonly string[]) =>
  a.length === b.length && [...a].sort().join('\u0000') === [...b].sort().join('\u0000')

export function differingFields(a: ContractFields, b: ContractFields): (keyof ContractFields)[] {
  const out: (keyof ContractFields)[] = []
  if (a.time_column !== b.time_column) out.push('time_column')
  if (!sameSet(a.required_predicates, b.required_predicates)) out.push('required_predicates')
  if (!sameSet(a.dimensions, b.dimensions)) out.push('dimensions')
  if (!sameSet(a.grains, b.grains)) out.push('grains')
  return out
}

export const FIELD_LABELS: Record<keyof ContractFields, string> = {
  time_column: 'Time column',
  required_predicates: 'Required predicates',
  dimensions: 'Dimensions',
  grains: 'Grains',
}

export function previewChanges(before: ApprovalPreview, after: ApprovalPreview): string[] {
  const changes: string[] = []
  if (before.canonical_sql !== after.canonical_sql) changes.push('the canonical SQL')
  if (contractAggregate(before.contract) !== contractAggregate(after.contract)) {
    changes.push('the aggregate')
  }
  if (contractTable(before.contract) !== contractTable(after.contract)) {
    changes.push('the registered table')
  }
  const b = asContractFields(before.contract)
  const a = asContractFields(after.contract)
  if (a && b) {
    for (const field of differingFields(b, a)) changes.push(FIELD_LABELS[field].toLowerCase())
  }
  return changes
}

export function findingsFor(
  findings: readonly ApprovalFinding[],
  field: keyof ContractFields | 'aggregate' | 'table' | 'timezone',
): string[] {
  return findings
    .filter((f) => f.path === field || f.path.startsWith(`${field}[`))
    .map((f) => f.message)
}

const FIELD_PATHS = ['time_column', 'required_predicates', 'dimensions', 'grains'] as const

export function unplacedFindings(findings: readonly ApprovalFinding[]): ApprovalFinding[] {
  return findings.filter(
    (f) => !FIELD_PATHS.some((field) => f.path === field || f.path.startsWith(`${field}[`)),
  )
}
