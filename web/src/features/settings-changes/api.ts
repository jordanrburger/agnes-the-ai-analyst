import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import type { StatusTone } from '../../patterns/statusWords'
import type { CardDecision } from './cardDecisions'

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
    setCredential: (card: SecretCard, value: string, allowedRepos: string[]): Promise<unknown> =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}/credentials/{kind}/{ref}', {
          params: { path: { agent_id: card.agent_id, kind: card.binding ?? '', ref: card.ref } },
          body: { value, config: card.kind === 'git' ? { allowed_repos: allowedRepos } : null },
        }),
      ),
    removeCredential: (card: SecretCard): Promise<unknown> =>
      unwrap(
        api.DELETE('/api/v1/agents/{agent_id}/credentials/{kind}/{ref}', {
          params: { path: { agent_id: card.agent_id, kind: card.binding ?? '', ref: card.ref } },
        }),
      ),
    createToken: async (card: SecretCard, name: string, days: number): Promise<string> =>
      tokenOf(
        await unwrap(
          api.POST('/api/v1/agents/{agent_id}/tokens', {
            params: { path: { agent_id: card.agent_id } },
            body: { name, expires_in_days: days },
          }),
        ),
      ),
    appSecrets: (card: AppSecretCard): Promise<AppSecretNames> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/secrets', { params: { path: { slug: card.app_slug } } }),
      ),
    setAppSecret: (card: AppSecretCard, entry: AppSecretEntry): Promise<AppSecretSaved> =>
      unwrap(
        api.PUT('/api/data-apps/{slug}/secrets/{name}', {
          params: { path: { slug: card.app_slug, name: card.name } },
          body: { value: entry.value, token_kind: entry.tokenKind, token_owner: entry.tokenOwner },
        }),
      ),
    deployApp: (card: AppSecretCard): Promise<unknown> =>
      unwrap(
        api.POST('/api/data-apps/{slug}/deploy', {
          params: { path: { slug: card.app_slug } },
          body: card.draft ? { mode: 'dev' } : {},
        }),
      ),
    rotateTriggerSecret: async (card: SecretCard): Promise<string> =>
      (
        await unwrap(
          api.POST('/api/v1/agents/{slug}/triggers/{trigger_id}/rotate-secret', {
            params: { path: { slug: card.agent_slug, trigger_id: card.trigger_id ?? '' } },
            body: {},
          }),
        )
      ).secret,
  }
}

export type SecretCard = {
  kind: 'connection' | 'git' | 'agent_token' | 'trigger_secret'
  agent_id: string
  agent_slug: string
  agent_name: string | null
  ref: string
  label: string
  binding: string | null
  trigger_id: string | null
  stored: boolean
}

export type AppSecretCard = {
  kind: 'data_app_secret'
  app_slug: string
  app_name: string
  name: string
  label: string
  stored: boolean
  draft: boolean
}

export type OfferedSecret = SecretCard | AppSecretCard

export type TokenKind = 'service' | 'personal'

export type AppSecretEntry = { value: string; tokenKind: TokenKind; tokenOwner: string }

export type AppSecretSaved = components['schemas']['DataAppSecretSetOut']

export type AppSecretNames = components['schemas']['DataAppSecretsListOut']

const tokenOf = (issued: unknown): string => {
  const token =
    typeof issued === 'object' && issued !== null && 'token' in issued ? issued.token : null
  return typeof token === 'string' ? token : ''
}

export type SettingsChangesClient = ReturnType<typeof settingsChangesApi> & {
  onDecided?: (decision: CardDecision) => void
}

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
  withdrawn: { label: 'Withdrawn', tone: 'stopped' },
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
  if (change.status === 'withdrawn') return `${agent} withdrew this change, nothing was changed`
  return `${agent}: settings changed`
}
