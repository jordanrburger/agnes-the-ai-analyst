import { computeStatus } from './status'
import type { AdminToken, TokenSort, TokenStatusFilter } from './types'

const STATUS_ORDER: { value: Exclude<TokenStatusFilter, 'all'>; label: string }[] = [
  { value: 'active', label: 'Active' },
  { value: 'expiring', label: 'Expiring soon' },
  { value: 'expired', label: 'Expired' },
  { value: 'revoked', label: 'Revoked' },
]

const SORT_OPTIONS: { value: string; label: string }[] = [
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

/** The legacy count-strip that IS the status filter (`admin_tokens.html`
    `#tokens-counts`) plus the sort select from the shared `.fbar` — folded
    into one page-local component (per the decomposer: this is not
    `ExclusiveFacetFilter` semantics, since a second click on the active
    status returns to "all"), passed through `IndexPage`'s `filter` slot. */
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
            // Never disable the card the caller is standing on — that would
            // strand them on an empty list with no way back from it.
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
      <select
        className="tok-sort-select"
        aria-label="Sort tokens"
        value={`${sort.key}:${sort.dir}`}
        onChange={(e) => {
          const [key, dir] = e.target.value.split(':')
          onSortChange({ key: key as TokenSort['key'], dir: (dir || 'desc') as TokenSort['dir'] })
        }}
      >
        {SORT_OPTIONS.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </div>
  )
}
