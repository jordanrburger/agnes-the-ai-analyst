export type DirectorySyncProviderKey = 'entra' | 'okta' | 'google'

export type DirectorySyncSourceName = 'sync:entra' | 'sync:okta' | 'sync:google'

export type DirectorySyncScope = 'ok' | 'missing' | 'unknown'

export interface DirectorySyncCounts {
  people: number
  stale: number
  owned: number
  filled: number
  shadowed: number
}

export interface DirectorySyncProvider {
  provider: DirectorySyncProviderKey
  source: DirectorySyncSourceName
  label: string
  configured: boolean
  scope: DirectorySyncScope
  missing_scope: string | null
  hint: string | null
  last_run_at: string | null
  last_success_at: string | null
  last_error: string | null
  last_error_at: string | null
  counts: DirectorySyncCounts
}

export interface DirectorySyncStatus {
  providers: DirectorySyncProvider[]
  schedule?: string | null
  last_sweep_at?: string | null
  departure_grace_days?: number | null
}

export interface DirectorySyncRunIn {
  provider?: DirectorySyncProviderKey | null
  limit?: number
}

export interface DirectorySyncRunProvider {
  provider: string
  skipped: boolean
  read: number
  updated: number
  unchanged: number
  gone: number
  failed: number
  not_eligible: number
  remaining: number
  missing_scope: string | null
}

export interface DirectorySyncRunResult {
  providers: DirectorySyncRunProvider[]
  timed_out: boolean
}

export const SYNC_RUN_LIMIT = 100

const SETTINGS_HREF: Record<DirectorySyncProviderKey, string> = {
  entra: '/admin/server-config/access#card-entra-group-source-section',
  okta: '/admin/server-config/access#card-group-sources-section',
  google: '/admin/server-config/access',
}

export function settingsHref(provider: DirectorySyncProviderKey): string {
  return SETTINGS_HREF[provider]
}
