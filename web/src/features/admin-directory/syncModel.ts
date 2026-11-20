import type { components } from '../../api/schema'

export type DirectorySyncProvider = components['schemas']['DirectorySyncProvider']
export type DirectorySyncStatus = components['schemas']['DirectorySyncStatus']
export type DirectorySyncCounts = components['schemas']['DirectorySyncCounts']
export type DirectorySyncRunIn = components['schemas']['DirectorySyncRunIn']
export type DirectorySyncRunProvider = components['schemas']['DirectorySyncRunProvider']
export type DirectorySyncRunResult = components['schemas']['DirectorySyncRunResult']
export type SyncPart = components['schemas']['SyncPart']
export type SyncReport = components['schemas']['SyncReport']
export type DirectorySyncProviderKey = DirectorySyncProvider['provider']

export interface DirectorySyncState {
  status: DirectorySyncStatus | null
  off: boolean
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
