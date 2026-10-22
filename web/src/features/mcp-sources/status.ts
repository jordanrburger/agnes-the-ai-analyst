import type { MCPSource } from './types'

export type SourceStatusKind =
  | 'ready'
  | 'per-user'
  | 'needs-auth'
  | 'needs-setup'
  | 'url-refused'
  | 'disabled'

export interface SourceStatus {
  kind: SourceStatusKind
  label: string
  dot: 'success' | 'warning' | 'info' | 'destructive' | 'neutral'
}

const STATUSES: Record<SourceStatusKind, SourceStatus> = {
  ready: { kind: 'ready', label: 'Ready', dot: 'success' },
  'per-user': { kind: 'per-user', label: 'Per user', dot: 'info' },
  'needs-auth': { kind: 'needs-auth', label: 'Needs auth', dot: 'warning' },
  'needs-setup': { kind: 'needs-setup', label: 'Needs setup', dot: 'info' },
  'url-refused': { kind: 'url-refused', label: 'URL refused', dot: 'destructive' },
  disabled: { kind: 'disabled', label: 'Disabled', dot: 'neutral' },
}

export function sourceStatus(source: MCPSource): SourceStatus {
  if (!source.enabled) return STATUSES.disabled
  if (source.url_policy_verdict?.verdict === 'would_refuse') return STATUSES['url-refused']
  if (source.scope === 'per_user' && source.enabled_tool_count > 0) return STATUSES['per-user']
  const auth = (source.auth_method ?? '').toLowerCase()
  if (auth === 'bearer' && !source.has_credential) return STATUSES['needs-auth']
  if (source.enabled_tool_count > 0) return STATUSES.ready
  if (auth === 'oauth') return STATUSES['needs-auth']
  return STATUSES['needs-setup']
}

export interface LastCheckView {
  text: string
  dot: 'success' | 'destructive' | 'neutral'
  title?: string
}

const OUTCOME_TEXT: Record<string, string> = {
  unreachable: 'could not connect',
  timeout: 'connected, no answer in time',
  auth_rejected: 'shared credential rejected',
  endpoint_error: 'the source answered with an error',
}

export function ageLabel(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return ''
  const seconds = Math.max(0, Math.floor((now.getTime() - new Date(iso).getTime()) / 1000))
  if (seconds < 60) return 'just now'
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`
  return `${Math.floor(seconds / 86400)} d ago`
}

export function lastCheckView(source: MCPSource, now: Date = new Date()): LastCheckView {
  const last = source.last_check
  if (!last || !last.available) {
    return { text: 'Unavailable', dot: 'neutral', title: 'Keeping a last check needs Postgres' }
  }
  if (!last.checked_at) return { text: 'Not checked yet', dot: 'neutral' }
  const age = ageLabel(last.checked_at, now)
  if (last.outcome === 'reachable') return { text: `OK · ${age}`, dot: 'success' }
  const error = last.error
  const what = OUTCOME_TEXT[last.outcome ?? ''] ?? (last.outcome || 'failed')
  const detail = error?.class && error.class !== 'Other' ? ` (${error.class})` : ''
  return {
    text: `Failed · ${age} — ${what}${detail}`,
    dot: 'destructive',
    title: error?.message ?? undefined,
  }
}

export function creatorLabel(source: MCPSource): string {
  const creator = source.created_by
  if (!creator) return 'unknown'
  const display = creator.label || creator.display || creator.id
  if (creator.kind === 'agent') {
    const funder = creator.funded_by
    return funder
      ? `agent ${display} (funded by ${funder.display || funder.id})`
      : `agent ${display}`
  }
  return display
}
