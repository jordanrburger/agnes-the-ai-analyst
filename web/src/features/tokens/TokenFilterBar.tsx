import type { CSSProperties } from 'react'
import { Select, type SelectItem } from '@keboola/design'
import {
  ExclusiveFacetFilter,
  type ExclusiveFacet,
  type ExclusiveFacetOptionTone,
} from '../../patterns'
import { computeStatus } from './status'
import type { AdminToken, TokenSort, TokenStatusFilter } from './types'

const SR_ONLY: CSSProperties = {
  position: 'absolute',
  width: 1,
  height: 1,
  padding: 0,
  margin: -1,
  overflow: 'hidden',
  clip: 'rect(0,0,0,0)',
  whiteSpace: 'nowrap',
  border: 0,
}

const STATUS_SELECT_OPTIONS: { value: TokenStatusFilter; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'active', label: 'Active' },
  { value: 'expiring', label: 'Expiring' },
  { value: 'expired', label: 'Expired' },
  { value: 'revoked', label: 'Revoked' },
]

const LAST_USED_SELECT_OPTIONS: { value: string; label: string }[] = [
  { value: 'any', label: 'Any time' },
  { value: 'never', label: 'Never used' },
  { value: '7d', label: '< 7 days ago' },
  { value: '30d', label: '< 30 days ago' },
  { value: 'gt30d', label: '> 30 days ago' },
  { value: 'gt90d', label: '> 90 days ago' },
]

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

  const sortValue = `${sort.key}:${sort.dir}`
  const currentSortLabel = SORT_OPTIONS.find((o) => o.value === sortValue)?.label ?? ''

  return (
    <div className="tok-filterbar">
      <ExclusiveFacetFilter
        variant="cards"
        facet={statusFacet}
        value={status}
        onChange={(next) => onStatusChange(next as TokenStatusFilter)}
      />
      <span style={SR_ONLY}>Sort tokens</span>
      <Select
        className="tok-sort-select"
        aria-label={currentSortLabel ? `Sort tokens ${currentSortLabel}` : 'Sort tokens'}
        sizing="small"
        items={SORT_OPTIONS}
        value={sortValue}
        onValueChange={(value) => {
          const [key, dir] = value.split(':')
          onSortChange({ key: key as TokenSort['key'], dir: (dir || 'desc') as TokenSort['dir'] })
        }}
      />
      <select
        id="flt-status"
        style={SR_ONLY}
        aria-hidden="true"
        tabIndex={-1}
        value={status}
        onChange={(event) => onStatusChange(event.target.value as TokenStatusFilter)}
      >
        {STATUS_SELECT_OPTIONS.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
      <select
        id="flt-last-used"
        style={SR_ONLY}
        aria-hidden="true"
        tabIndex={-1}
        defaultValue="any"
      >
        {LAST_USED_SELECT_OPTIONS.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </div>
  )
}
