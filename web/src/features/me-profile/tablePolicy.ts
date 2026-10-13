import type { TablePolicyRow } from './api'

const BLIND_REASONS = new Set([
  'empty_slice',
  'mapping_empty',
  'identity_unresolvable',
  'policy_error',
  'not_granted',
])
const MAX_SHOWN = 12
const RESERVED_SEEING = 4

export interface PolicyVerdict {
  text: string
  detail: string | null
}

export interface PolicyReadout {
  summary: string
  rows: TablePolicyRow[]
  hiddenText: string | null
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

export function policyRank(row: TablePolicyRow): number {
  const { policy } = row
  if (
    row.readable === false ||
    BLIND_REASONS.has(policy.reason) ||
    (policy.applies && policy.rows_visible === 0)
  )
    return 0
  return policy.applies ? 1 : 2
}

const isUncounted = (row: TablePolicyRow) =>
  row.readable !== false && row.policy.applies && row.policy.rows_visible == null

export function policyVerdict(row: TablePolicyRow): PolicyVerdict {
  const { policy } = row
  if (row.readable === false)
    return {
      text: 'Not shared',
      detail: policy.note || 'no data package granted to their groups carries this table',
    }
  if (policy.reason === 'mapping_empty')
    return {
      text: "Blocked — the filter's mapping table is empty",
      detail:
        policy.note ||
        'The table the row filter joins against has no rows yet, so the read is refused.',
    }
  if (policy.reason === 'identity_unresolvable')
    return {
      text: 'Blocked — identity does not resolve',
      detail:
        policy.note ||
        'The row filter has no single identity to bind against, so the read is refused.',
    }
  if (policy.reason === 'policy_error')
    return {
      text: 'Blocked — the row filter failed',
      detail: policy.note || 'The row filter on this table did not run, so the read is refused.',
    }
  if (policy.reason === 'empty_slice')
    return {
      text: 'No rows',
      detail: 'Shared with you — the row filter on it matches none of your rows.',
    }
  if (!policy.applies) return { text: 'Every row', detail: null }
  if (policy.rows_visible == null)
    return {
      text: 'Filtered — rows not counted',
      detail: policy.note || 'A row filter applies; the count was skipped.',
    }
  return { text: plural(policy.rows_visible, 'row', 'rows'), detail: null }
}

function summaryText(total: number, blind: number, uncounted: number): string {
  const tail = uncounted ? ` ${plural(uncounted, 'table', 'tables')} could not be counted.` : ''
  if (blind === 0 && uncounted === 0) return `Every one of ${total} tables shows you rows.`
  if (blind === 0) return `None of ${total} tables is known to show you nothing.${tail}`
  return `${blind} of ${total} tables show you nothing.${tail}`
}

export function policyReadout(tables: TablePolicyRow[]): PolicyReadout | null {
  if (tables.length === 0) return null
  const sorted = [...tables].sort(
    (a, b) => policyRank(a) - policyRank(b) || a.table_id.localeCompare(b.table_id),
  )
  const blind = sorted.filter((row) => policyRank(row) === 0)
  const seeing = sorted.filter((row) => policyRank(row) !== 0)
  const reserved = Math.min(seeing.length, RESERVED_SEEING)
  const blindShown = blind.slice(0, MAX_SHOWN - reserved)
  const seeingShown = seeing.slice(0, MAX_SHOWN - blindShown.length)
  const shown = [...blindShown, ...seeingShown]
  const hidden = sorted.filter((row) => !shown.includes(row))
  const hiddenBlind = hidden.filter((row) => policyRank(row) === 0).length
  const hiddenUncounted = hidden.some(isUncounted)
  let hiddenText: string | null = null
  if (hidden.length) {
    const rest = hiddenBlind
      ? `, ${hiddenBlind} of which show nothing`
      : hiddenUncounted
        ? ' — none of them is known to show nothing'
        : ' — every one of them shows rows'
    hiddenText = `+${hidden.length} more${rest}`
  }
  return {
    summary: summaryText(tables.length, blind.length, tables.filter(isUncounted).length),
    rows: shown,
    hiddenText,
  }
}
