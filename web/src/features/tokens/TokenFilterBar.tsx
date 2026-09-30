import { Select, type SelectItem } from '@keboola/design'
import {
  ExclusiveFacetFilter,
  type ExclusiveFacet,
  type ExclusiveFacetOptionTone,
} from '../../patterns'
import { computeStatus } from './status'
import type { AdminToken, TokenSort, TokenStatusFilter } from './types'

const STATUS_ORDER: {
  value: Exclude<TokenStatusFilter, 'all'>
  label: string
  tone: ExclusiveFacetOptionTone
}[] = [
  { value: 'active', label: 'Active', tone: 'success' },
  { value: 'expiring', label: 'Expiring soon', tone: 'warn' },
  { value: 'expired', label: 'Expired', tone: 'danger' },
  { value: 'revoked', label: 'Revoked', tone: 'muted' },
]

const SORT_OPTIONS: SelectItem[] = [
  { value: 'created_at:desc', label: 'Newest first' },
  { value: 'created_at:asc', label: 'Oldest first' },
  { value: 'last_used_at:desc', label: 'Recently used' },
  { value: 'last_used_at:asc', label: 'Least recently used' },
  { value: 'expires_at:asc', label: 'Expiring soonest' },
  { value: 'expires_at:desc', label: 'Expiring latest' },
  { value: 'user_email:asc', label: 'Owner A–Z' },
  { value: 'user_email:desc', label: 'Owner Z–A' },
]

export interface TokenFilterBarProps {
  /** Every token, unfiltered — counts are always over ALL tokens, never the
      filtered view (see `updateCounts`'s comment in the legacy script): a
      count that shrank as you filtered would answer a question nobody
      asked, and "Expired 0" is exactly the fact worth knowing before
      clicking. */
  tokens: AdminToken[]
  status: TokenStatusFilter
  onStatusChange: (status: TokenStatusFilter) => void
  sort: TokenSort
  onSortChange: (sort: TokenSort) => void
}

export function TokenFilterBar({
  tokens,
  status,
  onStatusChange,
  sort,
  onSortChange,
}: TokenFilterBarProps) {
  const now = Date.now()
  const counts: Record<Exclude<TokenStatusFilter, 'all'>, number> = {
    active: 0,
    expiring: 0,
    expired: 0,
    revoked: 0,
  }
  for (const t of tokens) counts[computeStatus(t, now)] += 1

  const statusFacet: ExclusiveFacet = {
    key: 'status',
    label: 'Token counts — filter by status',
    defaultValue: 'all',
    options: [
      { value: 'all', label: 'Total', count: tokens.length },
      ...STATUS_ORDER.map((s) => ({
        value: s.value,
        label: s.label,
        count: counts[s.value],
        tone: s.tone,
        disabled: status !== s.value && counts[s.value] === 0,
      })),
    ],
  }

  return (
    <div className="tok-filterbar">
      <ExclusiveFacetFilter
        variant="cards"
        facet={statusFacet}
        value={status}
        onChange={(next) => onStatusChange(next as TokenStatusFilter)}
      />
      <Select
        className="tok-sort-select"
        aria-label="Sort tokens"
        sizing="small"
        items={SORT_OPTIONS}
        value={`${sort.key}:${sort.dir}`}
        onValueChange={(value) => {
          const [key, dir] = value.split(':')
          onSortChange({ key: key as TokenSort['key'], dir: (dir || 'desc') as TokenSort['dir'] })
        }}
      />
    </div>
  )
}
