import { Select, type SelectItem } from '@keboola/design'
import { computeStatus } from './status'
import type { AdminToken, TokenSort, TokenStatusFilter } from './types'

const STATUS_ORDER: { value: Exclude<TokenStatusFilter, 'all'>; label: string }[] = [
  { value: 'active', label: 'Active' },
  { value: 'expiring', label: 'Expiring soon' },
  { value: 'expired', label: 'Expired' },
  { value: 'revoked', label: 'Revoked' },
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

  return (
    <div className="tok-filterbar">
      <div className="tokens-counts" role="group" aria-label="Token counts — filter by status">
        <button
          type="button"
          className="count-chip total"
          aria-pressed={status === 'all'}
          aria-label="Show all tokens"
          title="Show all tokens"
          onClick={() => onStatusChange('all')}
        >
          <span className="count-text">
            <span className="count-value">{tokens.length}</span>
            <span className="count-label">Total</span>
          </span>
        </button>
        {STATUS_ORDER.map((s) => (
          <button
            key={s.value}
            type="button"
            className={'count-chip ' + s.value}
            aria-pressed={status === s.value}
            disabled={status !== s.value && counts[s.value] === 0}
            aria-label={`Show only ${s.label.toLowerCase()} tokens`}
            title={`Show only ${s.label.toLowerCase()} tokens`}
            onClick={() => onStatusChange(status === s.value ? 'all' : s.value)}
          >
            <span className="dot" aria-hidden="true" />
            <span className="count-text">
              <span className="count-value">{counts[s.value]}</span>
              <span className="count-label">{s.label}</span>
            </span>
          </button>
        ))}
      </div>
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
