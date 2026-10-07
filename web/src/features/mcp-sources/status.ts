import type { MCPSource } from './types'

export type SourceStatusKind = 'connected' | 'needs-auth' | 'needs-setup' | 'error' | 'disabled'

export interface SourceStatus {
  kind: SourceStatusKind
  label: string
  dot: 'success' | 'warning' | 'info' | 'destructive' | 'neutral'
}

const STATUSES: Record<SourceStatusKind, SourceStatus> = {
  connected: { kind: 'connected', label: 'Connected', dot: 'success' },
  'needs-auth': { kind: 'needs-auth', label: 'Needs auth', dot: 'warning' },
  'needs-setup': { kind: 'needs-setup', label: 'Needs setup', dot: 'info' },
  error: { kind: 'error', label: 'Error', dot: 'destructive' },
  disabled: { kind: 'disabled', label: 'Disabled', dot: 'neutral' },
}

export function sourceStatus(source: MCPSource): SourceStatus {
  if (!source.enabled) return STATUSES.disabled
  if (source.url_policy_verdict?.verdict === 'would_refuse') return STATUSES.error
  const auth = (source.auth_method ?? '').toLowerCase()
  if (auth === 'bearer' && !source.has_vault_secret && !source.has_env_secret)
    return STATUSES['needs-auth']
  if (source.tool_count > 0) return STATUSES.connected
  if (auth === 'oauth') return STATUSES['needs-auth']
  return STATUSES['needs-setup']
}
