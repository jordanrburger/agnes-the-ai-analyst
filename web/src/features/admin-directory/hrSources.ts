import { ApiError, errorCode, fieldErrors, rawDetail } from '../../api/errors'
import type { components } from '../../api/schema'
import { sessionFetch } from '../../api/sessionExpiry'
import { ADMIN_DIRECTORY_KEY } from './api'

export type HrSourceConfig = components['schemas']['DirectorySourceConfig']
export type HrSourceCreate = components['schemas']['DirectorySourceCreate']
export type HrSourceTest = components['schemas']['DirectorySourceTest']
export type HrSourceSweep = components['schemas']['DirectorySourceSweep']
export type ScimToken = components['schemas']['ScimTokenOut']
export type WebhookRegistered = components['schemas']['DirectoryWebhookRegistered']
export type WebhookRotated = components['schemas']['DirectoryWebhookRotated']
export type WebhookPing = components['schemas']['DirectoryWebhookPing']
export type WebhookRedelivered = components['schemas']['DirectoryWebhookRedelivered']

export const WORKDAY = 'hris:workday'
export const PERSONIO = 'hris:personio'
export const SCIM = 'scim'

export type HrKind = typeof WORKDAY | typeof PERSONIO | typeof SCIM

export const HR_KINDS: readonly string[] = [WORKDAY, PERSONIO, SCIM]

export const isHrKind = (kind: string | null | undefined): kind is HrKind =>
  kind !== null && kind !== undefined && HR_KINDS.includes(kind)

const KIND_LABELS: Record<HrKind, string> = {
  [WORKDAY]: 'Workday',
  [PERSONIO]: 'Personio',
  [SCIM]: 'SCIM',
}

export const kindLabel = (kind: HrKind): string => KIND_LABELS[kind]

export const DEFAULT_WORKDAY_INTERVAL = 360
export const DEFAULT_DAILY_CHECK = '03:00'
export const DEPARTURE_GRACE_SETTING = 'directory.sync.departure_grace_days'

export const hrSourceKey = (name: string) => [...ADMIN_DIRECTORY_KEY, 'hr-source', name] as const

export const hrSourceHref = (name: string): string =>
  `/admin/directory?tab=sources&source=${encodeURIComponent(name)}`

const sourcePath = (name: string) => `/api/admin/directory/sources/${encodeURIComponent(name)}`

async function send<T>(
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE',
  path: string,
  body?: unknown,
): Promise<T> {
  const res = await sessionFetch(path, {
    method,
    credentials: 'include',
    headers: {
      Accept: 'application/json',
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) {
    const failure: unknown = await res.json().catch(() => null)
    const detail = rawDetail(failure)
    throw new ApiError(
      `${res.status}`,
      res.status,
      fieldErrors(failure),
      detail,
      failure,
      errorCode(detail) ?? errorCode(failure),
    )
  }
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

export const hrApi = {
  get: (name: string): Promise<HrSourceConfig> => send('GET', sourcePath(name)),
  create: (body: HrSourceCreate): Promise<HrSourceConfig> =>
    send('POST', '/api/admin/directory/sources', body),
  update: (name: string, body: Partial<HrSourceCreate>): Promise<unknown> =>
    send('PATCH', sourcePath(name), body),
  setSecret: (name: string, secret: string): Promise<{ name: string; secret_set: boolean }> =>
    send('PUT', `${sourcePath(name)}/secret`, { secret }),
  test: (name: string): Promise<HrSourceTest> => send('POST', `${sourcePath(name)}/test`),
  sweep: (name: string): Promise<HrSourceSweep> => send('POST', `${sourcePath(name)}/sweep`),
  issueToken: (name: string, expiresInDays?: number): Promise<ScimToken> =>
    send(
      'POST',
      `${sourcePath(name)}/scim-token`,
      expiresInDays === undefined ? undefined : { expires_in_days: expiresInDays },
    ),
  registerWebhook: (name: string): Promise<WebhookRegistered> =>
    send('POST', `${sourcePath(name)}/webhook`),
  removeWebhook: (name: string): Promise<void> => send('DELETE', `${sourcePath(name)}/webhook`),
  rotateWebhook: (name: string): Promise<WebhookRotated> =>
    send('POST', `${sourcePath(name)}/webhook/rotate`),
  pingWebhook: (name: string): Promise<WebhookPing> =>
    send('POST', `${sourcePath(name)}/webhook/ping`),
  redeliver: (name: string, since: string): Promise<WebhookRedelivered> =>
    send('POST', `${sourcePath(name)}/webhook/redeliver`, { since }),
}

export function hostOf(url: string | null | undefined): string | null {
  if (!url) return null
  try {
    return new URL(url).host
  } catch {
    return url
  }
}

const NEXT_STEPS: Record<string, string> = {
  credentials_rejected: 'Check the password or secret and test again.',
  unauthorized: 'Check the user name and password, or the client id and secret, and test again.',
  secret_missing: 'Set the password or secret first.',
  not_configured: 'Fill in the connection settings first.',
  bad_base_url: 'Check the address: it must start with https:// and reach the vendor’s API.',
  network:
    'Agnes could not reach the host. Check the address and that the host is reachable from this server.',
  rate_limited: 'The vendor is slowing requests down. Try again in a few minutes.',
  budget_exceeded: 'The read used its request budget. Raise the budget or read less often.',
  soap_fault: 'Fix what the message names in Workday and test again.',
  request_rejected: 'The vendor refused the request. Read its message and test again.',
  server_error:
    'Check the address, tenant and user. If they are right, the vendor had an error: try again later.',
  empty_listing: 'The vendor listed nobody. Check what the integration user may see.',
  bad_response:
    'Agnes did not understand the answer. Test again; if it repeats, tell the vendor’s support.',
  not_found: 'The vendor does not know this tenant or company. Check the name.',
  conflict: 'The vendor reports a conflict. Test again in a moment.',
  precondition_failed: 'The vendor needs a setting turned on first. Read its message.',
}

export function nextStep(code: string | null | undefined, missingScope?: string | null): string {
  if (code === 'permission_missing' || missingScope)
    return `Grant ${missingScope ?? 'the read permission'} to the integration and test again.`
  return (code && NEXT_STEPS[code]) || 'Test the connection to see what the vendor answers.'
}

export function lastErrorText(config: HrSourceConfig): string | null {
  if (!config.last_error) return null
  return config.last_error_message?.trim() || config.last_error
}

export function intervalOf(
  config: Pick<HrSourceConfig, 'kind' | 'interval_minutes'>,
): number | null {
  if (config.kind === WORKDAY) return config.interval_minutes ?? DEFAULT_WORKDAY_INTERVAL
  return null
}

export function nextRunAt(config: HrSourceConfig, now = new Date()): Date | null {
  if (config.kind === SCIM) return null
  if (config.kind === PERSONIO) {
    const [hours, minutes] = (config.daily_check_at ?? DEFAULT_DAILY_CHECK).split(':').map(Number)
    const next = new Date(now)
    next.setUTCHours(hours ?? 3, minutes ?? 0, 0, 0)
    if (next.getTime() <= now.getTime()) next.setUTCDate(next.getUTCDate() + 1)
    return next
  }
  const every = intervalOf(config)
  if (every === null) return null
  const last = config.last_sweep_at ? Date.parse(config.last_sweep_at) : NaN
  if (Number.isNaN(last)) return now
  return new Date(Math.max(last + every * 60_000, now.getTime()))
}

export function failureCode(error: unknown): string | undefined {
  if (!(error instanceof ApiError)) return undefined
  return error.code
}
