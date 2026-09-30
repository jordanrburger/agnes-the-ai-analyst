import type { components } from '../../api/schema'

export type AdminToken = components['schemas']['AdminTokenItem']

export type TokenStatus = 'active' | 'expiring' | 'expired' | 'revoked'

export type TokenStatusFilter = 'all' | TokenStatus

export type TokenSortKey = 'created_at' | 'last_used_at' | 'expires_at' | 'user_email'

export type SortDirection = 'asc' | 'desc'

export interface TokenSort {
  key: TokenSortKey
  dir: SortDirection
}
