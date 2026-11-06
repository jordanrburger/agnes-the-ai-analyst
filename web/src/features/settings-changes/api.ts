import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import type { StatusTone } from '../../patterns/statusWords'

export type SettingsChange = components['schemas']['AgentSettingsChangeOut']
export type SettingRow = components['schemas']['SettingChangeOut']

export function settingsChangesApi(api: ApiClient) {
  const path = (id: string) => ({ params: { path: { change_id: id } } })
  return {
    detail: (id: string): Promise<SettingsChange> =>
      unwrap(api.GET('/api/v1/agent-settings-changes/{change_id}', path(id))),
    undo: (id: string): Promise<SettingsChange> =>
      unwrap(api.POST('/api/v1/agent-settings-changes/{change_id}/undo', path(id))),
    confirm: (id: string): Promise<SettingsChange> =>
      unwrap(api.POST('/api/v1/agent-settings-changes/{change_id}/confirm', path(id))),
    decline: (id: string): Promise<SettingsChange> =>
      unwrap(api.POST('/api/v1/agent-settings-changes/{change_id}/decline', path(id))),
  }
}

export type SettingsChangesClient = ReturnType<typeof settingsChangesApi>

export function changeErrorText(error: unknown): string {
  const detail = (error as { detail?: unknown } | null)?.detail
  if (detail && typeof detail === 'object' && 'message' in detail && detail.message) {
    return String(detail.message)
  }
  return 'Could not complete that action.'
}

const STATUS: Record<string, { label: string; tone: StatusTone }> = {
  applying: { label: 'Applying', tone: 'running' },
  applied: { label: 'Changed', tone: 'ready' },
  failed: { label: 'Not changed', tone: 'stopped' },
  pending: { label: 'Needs you', tone: 'needs-you' },
  declined: { label: 'Declined', tone: 'stopped' },
  undone: { label: 'Undone', tone: 'stopped' },
  expired: { label: 'Expired', tone: 'stopped' },
}

export const changeStatusBadge = (change: Pick<SettingsChange, 'status'>) =>
  STATUS[change.status] ?? { label: change.status, tone: 'draft' as StatusTone }

export const changeHeading = (change: SettingsChange): string => {
  const agent = change.agent_name ?? 'Your agent'
  if (change.status === 'pending') return `${agent}: a change waits for your OK`
  if (change.status === 'expired') return `${agent}: a proposed change expired, nothing was changed`
  if (change.status === 'failed') return `${agent}: the change could not be made`
  if (change.status === 'applying') return `${agent}: applying a change`
  if (change.status === 'undone') return `${agent}: change undone`
  if (change.status === 'declined') return `${agent}: change declined`
  return `${agent}: settings changed`
}
