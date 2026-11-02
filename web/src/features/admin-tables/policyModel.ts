import type { ResultCell } from '../../patterns'
import type { PolicyColumn, PolicyCompileBody, PolicyPreview, PolicyRevision } from './policyApi'

export const OPERATORS = [
  { value: 'eq', label: 'equals' },
  { value: 'in', label: 'is one of' },
  { value: 'in_caller_groups', label: "is one of the caller's groups" },
  { value: 'eq_caller_email', label: "equals the caller's email" },
  { value: 'eq_caller_id', label: "equals the caller's ID" },
] as const

export const OPERATORS_WITH_VALUE = new Set(['eq', 'in'])

export const MASKS = [
  { value: 'hide', label: 'Hide', help: 'The column is omitted from the result entirely.' },
  {
    value: 'nullify',
    label: 'Nullify',
    help: 'The value is replaced with NULL; the column stays in the schema.',
  },
  {
    value: 'hash',
    label: 'Pseudonymize (hash)',
    help: 'md5, unsalted — prefer keyed pseudonym on a server-only table.',
  },
  {
    value: 'unmask',
    label: 'Unmask for groups',
    help: 'Verbatim for the listed groups, redacted/NULL for everyone else.',
  },
  {
    value: 'last4',
    label: 'Last 4',
    help: 'Keeps the last 4 characters, masks the rest. Text columns only.',
  },
  {
    value: 'email_partial',
    label: 'Email (partial)',
    help: 'Keeps the domain, redacts the local part (j*****@example.com). Text columns only.',
  },
  {
    value: 'pseudonymize_keyed',
    label: 'Pseudonymize (keyed)',
    help: "Keyed HMAC pseudonym under this instance's own key: stable and joinable. Text columns, not on a remote table.",
  },
  {
    value: 'tiered',
    label: 'Tiered by group',
    help: 'Reveals a different value per group, in order, with a default for everyone else.',
  },
] as const

const TEXT_ONLY = new Set(['last4', 'email_partial', 'pseudonymize_keyed'])
const NO_GROUPS = new Set(['hide', 'tiered'])
const TIER_REVEAL_IDS = ['show', 'nullify', 'hash', 'last4', 'email_partial', 'pseudonymize_keyed']

export function isTextType(type: string): boolean {
  const base = type.trim().toUpperCase()
  if (/[[\]]|STRUCT|MAP|LIST|ARRAY/.test(base)) return false
  return /^(VARCHAR|TEXT|STRING)\b/.test(base)
}

export function maskOptions(column: PolicyColumn | undefined, remote: boolean) {
  return MASKS.filter((mask) => {
    if (!TEXT_ONLY.has(mask.value)) return true
    if (!column || !isTextType(column.type)) return false
    return !(mask.value === 'pseudonymize_keyed' && remote)
  })
}

export function maskTakesGroups(mask: string): boolean {
  return mask !== '' && !NO_GROUPS.has(mask)
}

export function splitList(text: string): string[] {
  return text
    .split(',')
    .map((part) => part.trim())
    .filter(Boolean)
}

export interface Tier {
  groups: string[]
  reveal: string
}

function revealId(word: string): string | null {
  const key = word.trim().toLowerCase()
  if (key === 'show') return 'show'
  for (const id of TIER_REVEAL_IDS) {
    const label = MASKS.find((m) => m.value === id)?.label.toLowerCase()
    if (key === id || key === label) return id
  }
  return null
}

export function parseTiers(text: string): Tier[] | string {
  const tiers: Tier[] = []
  for (const chunk of text.split(';')) {
    if (!chunk.trim()) continue
    const [groups = '', reveal = ''] = chunk.split('=').map((part) => part.trim())
    const names = splitList(groups)
    if (names.length === 0) return 'Every tier needs at least one group, as Group=Reveal.'
    const id = revealId(reveal)
    if (!id)
      return `"${reveal || chunk.trim()}" is not something a tier can reveal. Use Show, Nullify, Pseudonymize (hash), Last 4, Email (partial) or Pseudonymize (keyed).`
    tiers.push({ groups: names, reveal: id })
  }
  return tiers.length > 0 ? tiers : 'Add at least one tier, as Group=Reveal.'
}

export interface RuleValues {
  column: string
  op: string
  value: string
}

export interface MaskValues {
  column: string
  mask: string
  groups: string
  tiers: string
  fallback: string
}

export function compileBody(
  rules: readonly RuleValues[],
  combine: string,
  masks: readonly MaskValues[],
): PolicyCompileBody {
  const row_rules = rules
    .filter((r) => r.column && r.op && (!OPERATORS_WITH_VALUE.has(r.op) || r.value.trim()))
    .map((r) => ({
      column: r.column,
      op: r.op,
      ...(OPERATORS_WITH_VALUE.has(r.op)
        ? { value: r.op === 'in' ? splitList(r.value) : r.value.trim() }
        : {}),
    }))
  const column_masks: Record<string, unknown> = {}
  for (const m of masks) {
    if (!m.column || !m.mask) continue
    if (m.mask === 'tiered') {
      const tiers = parseTiers(m.tiers)
      if (typeof tiers === 'string') continue
      column_masks[m.column] = { choice: 'tiered', tiers, default: m.fallback || 'nullify' }
    } else if (maskTakesGroups(m.mask) && splitList(m.groups).length > 0) {
      column_masks[m.column] = { choice: m.mask, groups: splitList(m.groups) }
    } else {
      column_masks[m.column] = m.mask
    }
  }
  return { row_rules, row_combine: combine, column_masks }
}

export function filtersNothing(sql: string): boolean {
  return !/\b(where|exclude|case)\b/i.test(sql)
}

export function personaOf(
  email: string,
  groups: string,
): { as_user: string } | { as_groups: string[] } | null {
  if (email.trim()) return { as_user: email.trim() }
  const names = splitList(groups)
  return names.length > 0 ? { as_groups: names } : null
}

function same(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b)
}

export interface PreviewTable {
  columns: string[]
  rows: ResultCell[][]
  changed: Set<string>
  removedRows: Set<number>
  hiddenColumns: Set<number>
  dropped: number
  comparable: boolean
}

export function previewTable(preview: PolicyPreview): PreviewTable {
  const visible = preview.columns.filter((c) => !c.hidden).map((c) => c.name)
  const policied = preview.sample_rows.slice(0, 20)
  const rows = policied.slice(0, 10).map((row) => visible.map((name) => row[name] as ResultCell))
  if (!preview.base_sample_comparable) {
    return {
      columns: visible,
      rows,
      changed: new Set(),
      removedRows: new Set(),
      hiddenColumns: new Set(),
      dropped: 0,
      comparable: false,
    }
  }
  const base = preview.base_sample_rows.slice(0, 20)
  const pairs = new Map<number, number>()
  const claimed = new Set<number>()
  const candidates = base
    .flatMap((row, baseIndex) =>
      policied.map((candidate, index) => ({
        baseIndex,
        index,
        score: visible.filter((name) => same(candidate[name], row[name])).length,
      })),
    )
    .filter((c) => c.score > 0)
    .sort((a, b) => b.score - a.score)
  for (const { baseIndex, index } of candidates) {
    if (pairs.has(baseIndex) || claimed.has(index)) continue
    pairs.set(baseIndex, index)
    claimed.add(index)
  }
  const dropped = Math.max(0, base.length - policied.length)
  const unclaimed = policied.map((_, index) => index).filter((index) => !claimed.has(index))
  const unmatched = base.map((_, index) => index).filter((index) => !pairs.has(index))
  unmatched.slice(0, Math.max(0, unmatched.length - dropped)).forEach((baseIndex, n) => {
    const index = unclaimed[n]
    if (index !== undefined) pairs.set(baseIndex, index)
  })
  const columns = preview.columns.map((c) => c.name)
  const hiddenColumns = new Set(preview.columns.flatMap((c, column) => (c.hidden ? [column] : [])))
  const changed = new Set<string>()
  const removedRows = new Set<number>()
  const shown = base.map((raw, baseIndex) => {
    const index = pairs.get(baseIndex)
    const row = index === undefined ? undefined : policied[index]
    if (!row) removedRows.add(baseIndex)
    return preview.columns.map((c, column) => {
      if (c.hidden) return '—'
      if (row && !same(row[c.name], raw[c.name])) changed.add(`${baseIndex}:${column}`)
      return (row ?? raw)[c.name] as ResultCell
    })
  })
  return {
    columns,
    rows: shown,
    changed,
    removedRows,
    hiddenColumns,
    dropped,
    comparable: true,
  }
}

export function revisionSummary(revision: PolicyRevision): string {
  if (revision.cleared) return 'Cleared the policy'
  return revision.policy_note?.trim() || 'Saved a policy (no note recorded)'
}

export interface PolicyAuditEntry {
  id: string
  who: string
  when: string
  summary: string
}

function auditParams(row: Record<string, unknown>): Record<string, unknown> {
  const raw = row.params
  if (raw && typeof raw === 'object') return raw as Record<string, unknown>
  if (typeof raw !== 'string') return {}
  try {
    const parsed: unknown = JSON.parse(raw)
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : {}
  } catch {
    return {}
  }
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

export function isPolicyAudit(row: Record<string, unknown>): boolean {
  if (row.action === 'access_policy.set' || row.action === 'access_policy.clear') return true
  const fields = auditParams(row).updated_fields
  return (
    Array.isArray(fields) &&
    (fields.includes('access_policy_sql') || fields.includes('access_policy_note'))
  )
}

export function policyAuditEntry(row: Record<string, unknown>, index: number): PolicyAuditEntry {
  const params = auditParams(row)
  const cleared = row.action === 'access_policy.clear' || params.access_policy_sql === '<empty>'
  return {
    id: text(row.id) || String(index),
    who: text(row.user_email) || text(row.user_name) || text(row.user_id) || 'unknown',
    when: text(row.timestamp),
    summary: cleared
      ? 'Cleared the policy'
      : text(params.access_policy_note) || 'Updated the policy (no note recorded)',
  }
}

const SAME_WRITE_MS = 5000

function auditTime(row: Record<string, unknown>): number {
  const time = Date.parse(text(row.timestamp))
  return Number.isNaN(time) ? 0 : time
}

export function policyAuditRows(
  direct: Record<string, unknown>[],
  legacy: Record<string, unknown>[],
): Record<string, unknown>[] {
  const policy = direct.filter(isPolicyAudit)
  const paired = new Set<number>()
  const older = legacy.filter(isPolicyAudit).filter((row) => {
    let best = -1
    let bestGap = SAME_WRITE_MS + 1
    policy.forEach((p, index) => {
      if (paired.has(index) || text(p.user_id) !== text(row.user_id)) return
      const gap = Math.abs(auditTime(p) - auditTime(row))
      if (gap <= SAME_WRITE_MS && gap < bestGap) {
        best = index
        bestGap = gap
      }
    })
    if (best < 0) return true
    paired.add(best)
    return false
  })
  return [...policy, ...older].sort((a, b) => auditTime(b) - auditTime(a))
}
