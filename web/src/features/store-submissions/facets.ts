import type { Facet, FacetSelection } from '../../patterns'
import type { StoreSubmissionAdminItem, StoreSubmitterItem, SubmissionsFilters } from './types'

const STATUS_TOKENS: ReadonlyArray<readonly [string, readonly string[]]> = [
  ['Pending', ['pending_llm', 'pending_inline']],
  ['Needs review', ['blocked_inline', 'blocked_llm', 'review_error']],
  ['Approved', ['approved']],
  ['Overridden', ['overridden']],
  ['Archived', ['archived']],
  ['Deleted', ['deleted']],
]

const TYPE_TOKENS: ReadonlyArray<readonly [string, string]> = [
  ['Skill', 'skill'],
  ['Agent', 'agent'],
  ['Plugin', 'plugin'],
]

function split(csv: string): string[] {
  return csv
    .split(',')
    .map((t) => t.trim())
    .filter(Boolean)
}

function statusLabels(item: StoreSubmissionAdminItem): string[] {
  const labels = STATUS_TOKENS.filter(([, tokens]) => tokens.includes(item.status)).map(
    ([label]) => label,
  )
  if (item.entity_visibility_status === 'archived') labels.push('Archived')
  return labels
}

function submitterLabel(item: StoreSubmitterItem): string {
  return item.submitter_email ?? item.submitter_id
}

export function submissionFacets(
  submitters: StoreSubmitterItem[],
  filters: SubmissionsFilters,
): Facet<StoreSubmissionAdminItem>[] {
  const options = submitters.map(submitterLabel)
  if (filters.submitter && !submitters.some((s) => s.submitter_id === filters.submitter))
    options.push(filters.submitter)
  const submitter: Facet<StoreSubmissionAdminItem> = {
    key: 'submitter',
    label: 'Submitter',
    values: (item) => {
      const known = submitters.find((s) => s.submitter_id === item.submitter_id)
      return [submitterLabel(known ?? item)]
    },
    options,
    single: true,
  }
  return [
    {
      key: 'status',
      label: 'Status',
      values: statusLabels,
      options: STATUS_TOKENS.map(([label]) => label),
      order: STATUS_TOKENS.map(([label]) => label),
    },
    {
      key: 'type',
      label: 'Type',
      values: (item) => TYPE_TOKENS.filter(([, t]) => t === item.type).map(([label]) => label),
      options: TYPE_TOKENS.map(([label]) => label),
      order: TYPE_TOKENS.map(([label]) => label),
    },
    submitter,
  ]
}

export function selectionOf(
  filters: SubmissionsFilters,
  submitters: StoreSubmitterItem[],
): FacetSelection {
  const statuses = split(filters.status)
  const types = split(filters.type)
  const selection: Record<string, string[]> = {}
  const status = STATUS_TOKENS.filter(([, tokens]) => tokens.some((t) => statuses.includes(t))).map(
    ([label]) => label,
  )
  const type = TYPE_TOKENS.filter(([, t]) => types.includes(t)).map(([label]) => label)
  if (status.length) selection.status = status
  if (type.length) selection.type = type
  if (filters.submitter) {
    const match = submitters.find((s) => s.submitter_id === filters.submitter)
    selection.submitter = [match ? submitterLabel(match) : filters.submitter]
  }
  return selection
}

export function filtersFromSelection(
  selection: FacetSelection,
  submitters: StoreSubmitterItem[],
  current: SubmissionsFilters,
): Partial<SubmissionsFilters> {
  const status = STATUS_TOKENS.filter(([label]) => selection.status?.includes(label)).flatMap(
    ([, tokens]) => tokens,
  )
  const type = TYPE_TOKENS.filter(([label]) => selection.type?.includes(label)).map(([, t]) => t)
  const picked = selection.submitter?.[0]
  const submitter = !picked
    ? ''
    : (submitters.find((s) => submitterLabel(s) === picked)?.submitter_id ??
      (picked === current.submitter ? current.submitter : ''))
  return { status: status.join(','), type: type.join(','), submitter }
}
