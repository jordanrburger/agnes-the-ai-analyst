import type { components } from '../../api/schema'

/** `app/api/tokens.py::AdminTokenItem` — the admin list row: every user's
    token, not just the caller's own (`user_id`/`user_email` added over the
    base `TokenListItem`). */
export type AdminToken = components['schemas']['AdminTokenItem']

/** `computeStatus`'s four outcomes (`admin_tokens.html`'s inline script) —
    revoked beats expired beats expiring-soon beats active. */
export type TokenStatus = 'active' | 'expiring' | 'expired' | 'revoked'

/** The count-strip's own value space: the four statuses, or back to
    everything. */
export type TokenStatusFilter = 'all' | TokenStatus

/** The legacy `#tok-sort` select's key half — `user_email` is the
    admin-only key (the profile sibling has no owner column). */
export type TokenSortKey = 'created_at' | 'last_used_at' | 'expires_at' | 'user_email'

export type SortDirection = 'asc' | 'desc'

export interface TokenSort {
  key: TokenSortKey
  dir: SortDirection
}
