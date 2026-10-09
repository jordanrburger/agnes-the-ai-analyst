import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { isEmptyValue } from '../../patterns/settings'
import {
  SettingsConfirmationRequired,
  type SettingsChange,
  type SettingValue,
} from '../../patterns/settingsParts'

export type SettingsResponse = components['schemas']['ServerConfigSettingsResponse']
export type ApiSetting = SettingsResponse['settings'][number]
export type SaveResponse = components['schemas']['ServerConfigUpdateResponse']

export type OverviewResponse = components['schemas']['ServerConfigOverviewResponse']
export type HistoryResponse = components['schemas']['ServerConfigHistoryResponse']

export type ChatReadiness = components['schemas']['ChatReadinessResponse']
export type DatasourceSecrets = components['schemas']['DatasourceSecretsResponse']

export type ConnectionTests = components['schemas']['ConnectionTestsResponse']
export const CONNECTION_TESTS_QUERY_KEY = ['server-config', 'connection-tests'] as const

export const CHAT_READINESS_QUERY_KEY = ['server-config', 'chat-readiness'] as const
export const SOURCE_CONNECTIONS_QUERY_KEY = ['server-config', 'source-connections'] as const

/** A named data source connection from the Data sources page. */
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

/** Server refusals the page answers with one more confirmation instead of an error. */
const CONFIRMATIONS: Record<string, { flag: string; title: string }> = {
  connection_change_affects_registrations: {
    flag: 'confirm_connection_change',
    title: 'Repoint a data source that tables already use?',
  },
  enforcement_mode_would_widen: {
    flag: 'confirm_widen',
    title: "Read BigQuery with the server's access instead of each person's?",
  },
}

/**
 * The patch for one leaf. The server deep-merges objects, so a key removed from a map has to
 * be sent as `null` or it would quietly stay stored.
 */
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

/** Nest the changed leaves under their section, `null` meaning "remove this page's override". */
export function patchFor(
  changes: SettingsChange[],
  sectionOf: (key: string) => { section: string; path: string[] } | undefined,
): Record<string, Record<string, unknown>> {
  const sections: Record<string, Record<string, unknown>> = {}
  for (const change of changes) {
    const at = sectionOf(change.item.key)
    if (!at) continue
    const fallsBack = isEmptyValue(change.after) && isEmptyValue(change.item.resetValue)
    const value = change.reset || fallsBack ? null : leafPatch(change.before, change.after)
    let node = (sections[at.section] ??= {})
    at.path.forEach((part, i) => {
      if (i === at.path.length - 1) node[part] = value
      else node = (node[part] ??= {}) as Record<string, unknown>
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

/** The refusal code: `code`, or `error` (connection change) or `reason` (BigQuery widening). */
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

/** Turns an API refusal into an Error with the server's plain hint, never raw JSON. */
async function plain<T>(request: Parameters<typeof unwrap<T>>[0]): Promise<T> {
  try {
    return await unwrap(request)
  } catch (err) {
    if (err instanceof ApiError) {
      const raw = typeof err.detail === 'string' ? err.detail : (codeOf(err.detail) ?? '')
      const known = Object.keys(KEY_ERRORS).find((code) => raw.startsWith(code))
      throw new Error(known ? KEY_ERRORS[known] : messageOf(err.detail, err.message), {
        cause: err,
      })
    }
    throw err
  }
}

export const KEY_ERRORS: Record<string, string> = {
  unknown_datasource_secret: "Agnes doesn't know that key. Reload the page and try again.",
  invalid_gws_client_id: "That doesn't look like a Google client ID.",
  invalid_service_account_json:
    "That isn't a Google service account key. Paste the whole JSON file you downloaded from Google Cloud.",
  vault_key_not_configured:
    "This server can't store keys yet. Ask whoever runs it to set AGNES_VAULT_KEY.",
}

/** Connection-test failures in plain words; the server's hint is kept as the reason. */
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
      return `Agnes couldn't sign in to Google Cloud. ${hint}`.trim()
    case 'cross_project_forbidden':
    case 'bq_forbidden':
      return `${service} said no: the account doesn't have permission. ${hint}`.trim()
    case 'timeout':
      return `${service} didn't answer in time. Try again in a moment.`
    default:
      return `Agnes couldn't reach ${service}. ${hint}`.trim()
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
    /** The models the AI company offers (live where it can list them, otherwise a curated list). */
    aiModels: (): Promise<components['schemas']['CodeReviewModelsResponse']> =>
      unwrap(api.GET('/api/admin/artifacts/code-review/models')),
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
    testChatKey: async (): Promise<{ ok: boolean; text: string }> => {
      const result = await plain(api.POST('/admin/chat/secrets/test'))
      const key = result.anthropic_api_key
      const sandbox = result.docker_sandbox
      const problems = [
        !key.ok && `the AI company turned it down (${key.detail || 'no reason given'})`,
        sandbox &&
          !sandbox.ok &&
          `the chat sandbox isn't working (${sandbox.detail || 'no reason given'})`,
      ].filter(Boolean)
      if (!problems.length)
        return {
          ok: true,
          text: sandbox
            ? 'Chat can reach the AI company and its sandbox.'
            : 'Chat can reach the AI company.',
        }
      return { ok: false, text: `Chat won't work yet: ${problems.join('; ')}.` }
    },
    /** One tiny real call with the AI settings, through the same path the AI features use. */
    testAiKey: async (): Promise<{ ok: boolean; text: string }> => {
      const r = await plain(
        api.POST('/api/admin/artifacts/code-review/test', { body: { model: '' } }),
      )
      return r.ok
        ? { ok: true, text: `Agnes reached the AI company${r.model ? ` with ${r.model}` : ''}.` }
        : { ok: false, text: r.detail || "Agnes couldn't use the key." }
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
          text: `Agnes reached Keboola and can see ${r.bucket_count} bucket${r.bucket_count === 1 ? '' : 's'}.`,
        }
      } catch (err) {
        return { ok: false, text: testFailure(err, 'Keboola') }
      }
    },
    setAiKey: async (value: string): Promise<string> =>
      (await unwrap(api.PUT('/api/admin/ai/key', { body: { value } }))).reference,
    removeAiKey: async (): Promise<void> => {
      await plain(api.DELETE('/api/admin/ai/key'))
    },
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
        if (r.ok)
          return {
            ok: true,
            text: `Agnes reached ${service}${r.project_name ? ` (project ${r.project_name})` : ''}.`,
          }
        return { ok: false, text: r.error || r.detail || `Agnes couldn't reach ${service}.` }
      } catch (err) {
        return { ok: false, text: testFailure(err, service) }
      }
    },
    testBigQuery: async (): Promise<{ ok: boolean; text: string }> => {
      try {
        const r = await unwrap(api.POST('/api/admin/bigquery/test-connection'))
        return { ok: true, text: `Agnes reached BigQuery (project ${r.data_project}).` }
      } catch (err) {
        return { ok: false, text: testFailure(err, 'BigQuery') }
      }
    },
    /** Restarts every process the waiting changes need; the API, which answers, goes last. */
    restart: async (targets: string[]): Promise<string> => {
      const order = ['scheduler', 'worker', 'gateway', 'api'] as const
      const wanted = order.filter((t) => targets.includes(t))
      try {
        let servingRestarts = false
        for (const target of wanted.length ? wanted : (['api'] as const)) {
          const created = await unwrap(
            api.POST('/api/admin/processes/restart', { body: { target } }),
          )
          servingRestarts ||= created.affects_serving_process
        }
        return servingRestarts
          ? 'Restarting. Agnes is back in about a minute; this page reconnects by itself.'
          : 'Restart requested. Agnes picks up the saved changes in about a minute.'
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
