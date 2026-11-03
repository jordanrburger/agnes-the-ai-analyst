import type { FormValues } from '../../patterns/FormPage'

import type { AgentSettings, AgentSettingsUpdate, AgentStatus, Digest, Wake } from './api'
import { pluralize } from '../../patterns/pluralize'

export function dispositionText(counts: Record<string, number>): string {
  const parts = Object.entries(counts)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([name, count]) => `${count} ${name}`)
  return parts.length > 0 ? parts.join(', ') : 'no events'
}

const WAKE_STATE: Record<string, string> = {
  done: 'Checked',
  deferred: 'Waiting',
  running: 'Checking',
  queued: 'Queued',
  failed: 'Failed',
}

export function wakeStateText(wake: Wake): string {
  const state = WAKE_STATE[wake.state] ?? wake.state
  return wake.defer_reason ? `${state} (${wake.defer_reason.replace(/_/g, ' ')})` : state
}

export function agentState(status: AgentStatus): string {
  if (!status.provisioned) return 'Starts once you follow an artifact'
  if (status.pause_reason === 'budget') return 'Paused: this month’s budget is used'
  if (status.pause_reason) return 'Paused'
  return 'Checking your artifacts for changes'
}

export function digestLabel(digest: Digest): string {
  const items = pluralize(digest.items.length, 'change', 'changes')
  const skipped = pluralize(digest.skipped.length, 'skipped change', 'skipped changes')
  return `${digest.local_date} — ${items}, ${skipped}`
}

export function failureText(error: unknown): string {
  return error instanceof Error && error.message ? error.message : 'Something went wrong.'
}

export const DEFAULT_ZONE = '__instance_default__'

export function settingsValues(settings: AgentSettings): FormValues {
  return {
    auto_follow: settings.auto_follow,
    digest_local_time:
      settings.digest_local_time_source === 'personal' ? settings.digest_local_time : '',
    timezone: settings.timezone_source === 'personal' ? settings.timezone : DEFAULT_ZONE,
  }
}

export function settingsChanges(settings: AgentSettings, values: FormValues): AgentSettingsUpdate {
  const before = settingsValues(settings)
  const changes: AgentSettingsUpdate = {}
  if (values.auto_follow !== before.auto_follow) changes.auto_follow = values.auto_follow === true
  for (const name of ['digest_local_time', 'timezone'] as const) {
    const raw = String(values[name] ?? '').trim()
    const value = raw === DEFAULT_ZONE ? '' : raw
    const baseline = String(before[name] ?? '')
    if (raw !== baseline) changes[name] = value || null
  }
  return changes
}
