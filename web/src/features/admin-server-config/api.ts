import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { currentBrand } from '../../brand'
import { isEmptyValue } from '../../patterns/settings'
import {
  SettingsConfirmationRequired,
  type SettingsChange,
  type SettingValue,
} from '../../patterns/settingsParts'
import { pluralize } from '../../patterns/pluralize'

export type SettingsResponse = components['schemas']['ServerConfigSettingsResponse']
export type ApiSetting = SettingsResponse['settings'][number]
export type SaveResponse = components['schemas']['ServerConfigUpdateResponse']

export type OverviewResponse = components['schemas']['ServerConfigOverviewResponse']
export type HistoryResponse = components['schemas']['ServerConfigHistoryResponse']

export type ChatReadiness = components['schemas']['ChatReadinessResponse']
export type DatasourceSecrets = components['schemas']['DatasourceSecretsResponse']

export type ConnectionTests = components['schemas']['ConnectionTestsResponse']
export const CONNECTION_TESTS_QUERY_KEY = ['server-config', 'connection-tests'] as const
export const AI_KEY_QUERY_KEY = ['server-config', 'ai-key'] as const

export type ProviderKeyStatus = components['schemas']['ProviderKeyStatus']
export type ProviderStatus = components['schemas']['LlmProviderStatus']
export const providerKeyQueryKey = (name: string) =>
  ['server-config', 'ai-provider-key', name] as const
export const PROVIDER_STATUSES_QUERY_KEY = ['server-config', 'ai-provider-statuses'] as const

export const CHAT_READINESS_QUERY_KEY = ['server-config', 'chat-readiness'] as const
export const SOURCE_CONNECTIONS_QUERY_KEY = ['server-config', 'source-connections'] as const

export interface SourceConnection {
  id: string
  name: string
  source_type: string
  is_default?: boolean
  config?: Record<string, unknown> | null
  token_env?: string | null
  has_secret?: boolean
}
export const DATASOURCE_SECRETS_QUERY_KEY = ['server-config', 'datasource-secrets'] as const

export const SETTINGS_QUERY_KEY = ['server-config', 'settings'] as const
export const OVERVIEW_QUERY_KEY = ['server-config', 'overview'] as const
export const HISTORY_QUERY_KEY = ['server-config', 'history'] as const
export const GOOGLE_GROUP_SOURCE_QUERY_KEY = ['server-config', 'google-group-source'] as const

const CONFIRMATIONS: Record<string, { flag: string; title: string }> = {
  connection_change_affects_registrations: {
    flag: 'confirm_connection_change',
    title: 'Repoint a data source that tables already use?',
  },
  enforcement_mode_would_widen: {
    flag: 'confirm_widen',
    title: "Read BigQuery with the server's access instead of each person's?",
  },
  ai_provider_needs_acknowledgement: {
    flag: 'acknowledge_subprocessor',
    title: 'Send customer data to a new AI provider?',
  },
}

function leafPatch(before: SettingValue, after: SettingValue): unknown {
  const isObject = (v: unknown): v is Record<string, unknown> =>
    !!v && typeof v === 'object' && !Array.isArray(v)
  if (!isObject(before) || !isObject(after)) return after
  const patch: Record<string, unknown> = {}
  for (const key of Object.keys(before)) if (!(key in after)) patch[key] = null
  for (const [key, value] of Object.entries(after)) {
    patch[key] = leafPatch((before[key] ?? null) as SettingValue, value as SettingValue)
  }
  return patch
}

export function patchFor(
  changes: SettingsChange[],
  sectionOf: (key: string) => { section: string; path: string[] } | undefined,
): Record<string, Record<string, unknown>> {
  const sections: Record<string, Record<string, unknown>> = Object.create(null)
  for (const change of changes) {
    const at = sectionOf(change.item.key)
    if (!at) continue
    const fallsBack = isEmptyValue(change.after) && isEmptyValue(change.item.resetValue)
    const value = change.reset || fallsBack ? null : leafPatch(change.before, change.after)
    let node = (sections[at.section] ??= Object.create(null))
    at.path.forEach((part, i) => {
      if (i === at.path.length - 1) node[part] = value
      else node = (node[part] ??= Object.create(null)) as Record<string, unknown>
    })
  }
  return sections
}

type Detail = {
  code?: unknown
  error?: unknown
  reason?: unknown
  hint?: unknown
  message?: unknown
  detail?: unknown
}

export function codeOf(detail: unknown): string | undefined {
  if (detail && typeof detail === 'object') {
    const d = detail as Detail
    const code = d.code ?? d.error ?? d.reason
    return typeof code === 'string' ? code : undefined
  }
  if (typeof detail === 'string') return Object.keys(CONFIRMATIONS).find((c) => detail.includes(c))
  return undefined
}

export function messageOf(detail: unknown, fallback: string): string {
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object') {
    const d = detail as Detail
    for (const field of [d.hint, d.message, d.detail]) if (typeof field === 'string') return field
  }
  return fallback
}

async function plain<T>(request: Parameters<typeof unwrap<T>>[0]): Promise<T> {
  try {
    return await unwrap(request)
  } catch (err) {
    if (err instanceof ApiError) {
      const raw = typeof err.detail === 'string' ? err.detail : (codeOf(err.detail) ?? '')
      const keyErrors = keyErrorTexts(currentBrand().full)
      const known = Object.keys(keyErrors).find((code) => raw.startsWith(code))
      throw new Error(known ? keyErrors[known] : messageOf(err.detail, err.message), {
        cause: err,
      })
    }
    throw err
  }
}

export const keyErrorTexts = (brandName: string): Record<string, string> => ({
  unknown_datasource_secret: `${brandName} doesn't know that key. Reload the page and try again.`,
  invalid_gws_client_id: "That doesn't look like a Google client ID.",
  invalid_service_account_json:
    "That isn't a Google service account key. Paste the whole JSON file you downloaded from Google Cloud.",
  vault_key_not_configured:
    "This server can't store keys yet. Ask whoever runs it to set AGNES_VAULT_KEY.",
  llm_model_routing_disabled:
    "Route AI calls by task is off, so named providers can't be changed. Turn it on and save first.",
})

function testFailure(err: unknown, service: string): string {
  if (!(err instanceof ApiError)) return err instanceof Error ? err.message : String(err)
  const d = (err.detail ?? {}) as { kind?: unknown; hint?: unknown; message?: unknown }
  const hint = typeof d.hint === 'string' ? d.hint : typeof d.message === 'string' ? d.message : ''
  switch (d.kind) {
    case 'not_configured':
      return `${service} isn't set up yet. ${hint}`.trim()
    case 'invalid_token':
      return `${service} turned the key down. Check it, or paste a new one.`
    case 'auth_failed':
      return `${currentBrand().full} couldn't sign in to Google Cloud. ${hint}`.trim()
    case 'cross_project_forbidden':
    case 'bq_forbidden':
      return `${service} said no: the account doesn't have permission. ${hint}`.trim()
    case 'timeout':
      return `${service} didn't answer in time. Try again in a moment.`
    default:
      return `${currentBrand().full} couldn't reach ${service}. ${hint}`.trim()
  }
}

export function serverConfigApi(api: ApiClient) {
  return {
    settings: (): Promise<SettingsResponse> => unwrap(api.GET('/api/admin/server-config/settings')),
    overview: (): Promise<OverviewResponse> => unwrap(api.GET('/api/admin/server-config/overview')),
    history: (area?: string, limit = 50): Promise<HistoryResponse> =>
      unwrap(
        api.GET('/api/admin/server-config/history', {
          params: { query: area ? { area, limit } : { limit } },
        }),
      ),
    aiModels: (
      via: 'ai' | 'chat' = 'ai',
    ): Promise<components['schemas']['CodeReviewModelsResponse']> =>
      unwrap(api.GET('/api/admin/artifacts/code-review/models', { params: { query: { via } } })),
    connectionTests: (): Promise<ConnectionTests> =>
      unwrap(api.GET('/api/admin/server-config/connection-tests')),
    recordConnectionTest: async (
      connection: string,
      ok: boolean,
      text: string,
      fingerprint = '',
    ): Promise<void> => {
      await unwrap(
        api.POST('/api/admin/server-config/connection-tests', {
          body: { connection, ok, text: text.slice(0, 300), fingerprint },
        }),
      )
    },
    chatReadiness: (): Promise<ChatReadiness> => unwrap(api.GET('/admin/chat/readiness')),
    removeChatKey: async (): Promise<void> => {
      await plain(api.DELETE('/admin/chat/secrets/anthropic_api_key'))
    },
    saveChatKey: async (key: string): Promise<void> => {
      await plain(api.POST('/admin/chat/secrets', { body: { anthropic_api_key: key } }))
    },
    saveChatGatewayKey: async (value: string): Promise<void> => {
      await plain(api.PUT('/api/admin/ai/chat-gateway/key', { body: { value } }))
    },
    removeChatGatewayKey: async (): Promise<void> => {
      await plain(api.DELETE('/api/admin/ai/chat-gateway/key'))
    },
    testChatKey: async (
      viaGateway = false,
      withoutClaude = false,
    ): Promise<{ ok: boolean; text: string }> => {
      const result = await plain(api.POST('/admin/chat/secrets/test'))
      const key = result.anthropic_api_key
      const sandbox = result.docker_sandbox
      const upstream = viaGateway ? 'your LLM gateway' : 'the AI company'
      if (withoutClaude && (!sandbox || sandbox.ok))
        return {
          ok: true,
          text: sandbox
            ? "Chat's sandbox works, and chat needs no key here."
            : 'Chat needs no key here.',
        }
      const problems = [
        !withoutClaude &&
          !key.ok &&
          `${upstream} turned it down (${key.detail || 'no reason given'})`,
        sandbox &&
          !sandbox.ok &&
          `the chat sandbox isn't working (${sandbox.detail || 'no reason given'})`,
      ].filter(Boolean)
      if (!problems.length)
        return {
          ok: true,
          text: sandbox
            ? `Chat can reach ${upstream} and its sandbox.`
            : `Chat can reach ${upstream}.`,
        }
      return { ok: false, text: `Chat won't work yet: ${problems.join('; ')}.` }
    },
    testAiKey: async (): Promise<{ ok: boolean; text: string }> => {
      const r = await plain(
        api.POST('/api/admin/artifacts/code-review/test', { body: { model: '' } }),
      )
      const brand = currentBrand().full
      return r.ok
        ? { ok: true, text: `${brand} reached the AI company${r.model ? ` with ${r.model}` : ''}.` }
        : { ok: false, text: r.detail || `${brand} couldn't use the key.` }
    },
    datasourceSecrets: (): Promise<DatasourceSecrets> =>
      unwrap(api.GET('/api/admin/datasource-secrets')),
    setDatasourceSecret: async (name: string, value: string): Promise<void> => {
      await plain(
        api.PUT('/api/admin/datasource-secrets/{name}', {
          params: { path: { name } },
          body: { value },
        }),
      )
    },
    removeDatasourceSecret: async (name: string): Promise<void> => {
      await plain(
        api.DELETE('/api/admin/datasource-secrets/{name}', { params: { path: { name } } }),
      )
    },
    testKeboola: async (): Promise<{ ok: boolean; text: string }> => {
      try {
        const r = await unwrap(api.POST('/api/admin/keboola/test-connection'))
        return {
          ok: true,
          text: `${currentBrand().full} reached Keboola and can see ${pluralize(r.bucket_count, 'bucket')}.`,
        }
      } catch (err) {
        return { ok: false, text: testFailure(err, 'Keboola') }
      }
    },
    aiKeySaved: async (): Promise<boolean> => (await unwrap(api.GET('/api/admin/ai/key'))).set,
    setAiKey: async (value: string): Promise<void> => {
      await plain(api.PUT('/api/admin/ai/key', { body: { value } }))
    },
    removeAiKey: async (): Promise<void> => {
      await plain(api.DELETE('/api/admin/ai/key'))
    },
    providerKey: (name: string): Promise<ProviderKeyStatus> =>
      unwrap(api.GET('/api/admin/ai/providers/{name}/key', { params: { path: { name } } })),
    setProviderKey: async (name: string, value: string): Promise<void> => {
      await plain(
        api.PUT('/api/admin/ai/providers/{name}/key', {
          params: { path: { name } },
          body: { value },
        }),
      )
    },
    removeProviderKey: async (name: string): Promise<void> => {
      await plain(api.DELETE('/api/admin/ai/providers/{name}/key', { params: { path: { name } } }))
    },
    providerStatuses: async (): Promise<Record<string, ProviderStatus>> =>
      (
        await unwrap(
          api.GET('/api/admin/telemetry/llm-routes', { params: { query: { window: '1d' } } }),
        )
      ).providers,
    sourceConnections: async (): Promise<SourceConnection[]> =>
      (await unwrap(api.GET('/api/admin/source-connections'))) as SourceConnection[],
    testSourceConnection: async (
      id: string,
      service: string,
    ): Promise<{ ok: boolean; text: string }> => {
      try {
        const r = (await unwrap(
          api.POST('/api/admin/source-connections/{connection_id}/test', {
            params: { path: { connection_id: id } },
          }),
        )) as { ok?: boolean; project_name?: string; error?: string; detail?: string }
        const brand = currentBrand().full
        if (r.ok)
          return {
            ok: true,
            text: `${brand} reached ${service}${r.project_name ? ` (project ${r.project_name})` : ''}.`,
          }
        return { ok: false, text: r.error || r.detail || `${brand} couldn't reach ${service}.` }
      } catch (err) {
        return { ok: false, text: testFailure(err, service) }
      }
    },
    testBigQuery: async (): Promise<{ ok: boolean; text: string }> => {
      try {
        const r = await unwrap(api.POST('/api/admin/bigquery/test-connection'))
        return {
          ok: true,
          text: `${currentBrand().full} reached BigQuery (project ${r.data_project}).`,
        }
      } catch (err) {
        return { ok: false, text: testFailure(err, 'BigQuery') }
      }
    },
    restart: async (targets: string[]): Promise<string> => {
      const order = ['scheduler', 'worker', 'gateway', 'api'] as const
      const wanted = order.filter((t) => targets.includes(t))
      try {
        let servingRestarts = false
        const cooling: string[] = []
        for (const target of wanted.length ? wanted : (['api'] as const)) {
          try {
            const created = await unwrap(
              api.POST('/api/admin/processes/restart', { body: { target } }),
            )
            servingRestarts ||= created.affects_serving_process
          } catch (err) {
            if (err instanceof ApiError && err.status === 429) {
              cooling.push(target)
              continue
            }
            throw err
          }
        }
        if (cooling.length)
          throw new Error(
            `Restart of ${cooling.join(', ')} was requested less than 2 minutes ago, before your latest save. Try again in a couple of minutes.`,
          )
        return servingRestarts
          ? 'Restarting. Processes restart one at a time, each back in about a minute; this page reconnects by itself.'
          : 'Restart requested. Processes restart one at a time and pick up the saved changes as each comes back.'
      } catch (err) {
        if (err instanceof ApiError)
          throw new Error(messageOf(err.detail, err.message), { cause: err })
        throw err
      }
    },
    save: async (
      sections: Record<string, Record<string, unknown>>,
      confirmations: string[],
    ): Promise<SaveResponse> => {
      try {
        return await unwrap(
          api.POST('/api/admin/server-config', {
            body: {
              sections,
              confirm_danger: true,
              confirm_connection_change: confirmations.includes('confirm_connection_change'),
              confirm_widen: confirmations.includes('confirm_widen'),
              acknowledge_subprocessor: confirmations.includes('acknowledge_subprocessor'),
            },
          }),
        )
      } catch (err) {
        if (err instanceof ApiError && err.status === 409) {
          const code = codeOf(err.detail)
          const ask = code ? CONFIRMATIONS[code] : undefined
          if (ask) {
            throw new SettingsConfirmationRequired(
              ask.flag,
              ask.title,
              messageOf(err.detail, 'The server asks you to confirm this change.'),
            )
          }
        }
        if (err instanceof ApiError)
          throw new Error(messageOf(err.detail, err.message), { cause: err })
        throw err
      }
    },
  }
}

export type ServerConfigApi = ReturnType<typeof serverConfigApi>
