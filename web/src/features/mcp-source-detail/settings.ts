import type { FormValues, SelectOption } from '../../patterns/FormPage'
import { mcpDisplayNamesOn } from '../mcp-sources/displayName'
import type { MCPSourceDetail, UpdateMCPSourceRequest } from './types'

export const TRANSPORT_OPTIONS: SelectOption[] = [
  { value: 'stdio', label: 'stdio (subprocess)' },
  { value: 'http', label: 'http (streamable)' },
  { value: 'sse', label: 'sse (server-sent events)' },
]

export const SCOPE_OPTIONS: SelectOption[] = [
  { value: 'shared', label: 'shared (one server-wide secret)' },
  { value: 'per_user', label: 'per_user (each analyst supplies their own)' },
]

const NO_AUTH = 'none'

const AUTH_OPTIONS: SelectOption[] = [
  { value: NO_AUTH, label: 'none' },
  { value: 'bearer', label: 'bearer (env var)' },
  { value: 'oauth', label: 'oauth (per-user browser connect)' },
]

function supportedAuth(value: string): boolean {
  return AUTH_OPTIONS.some((o) => o.value === value)
}

export function authOptions(stored: string | null | undefined): SelectOption[] {
  if (!stored || supportedAuth(stored)) return AUTH_OPTIONS
  return [...AUTH_OPTIONS, { value: stored, label: `${stored} (no longer supported)` }]
}

export function staleAuthMessage(values: FormValues): string | null {
  const method = text(values, 'auth_method')
  return method && !supportedAuth(method)
    ? `${method} is no longer supported. Pick another auth method before saving.`
    : null
}

export function envText(env: Record<string, string> | undefined): string {
  return Object.entries(env ?? {})
    .map(([key, value]) => `${key}=${value}`)
    .join('\n')
}

export function parseEnv(raw: string): Record<string, string> {
  const env: Record<string, string> = {}
  for (const line of raw.split('\n')) {
    const text = line.trim()
    const at = text.indexOf('=')
    if (at < 1) continue
    const key = text.slice(0, at).trim()
    if (key) env[key] = text.slice(at + 1).trim()
  }
  return env
}

export function settingsValues(
  source: MCPSourceDetail,
  displayNames: boolean = mcpDisplayNamesOn(),
): FormValues {
  const transport = source.transport || 'stdio'
  return {
    ...(displayNames ? { display_name: source.display_name ?? '' } : { name: source.name ?? '' }),
    transport,
    command: source.command ?? '',
    args: (source.args ?? []).join('\n'),
    url: transport === 'stdio' ? '' : (source.url ?? ''),
    scope: source.scope || 'shared',
    connect_hint: source.connect_hint ?? '',
    env: envText(source.env),
    auth_method: source.auth_method || NO_AUTH,
    auth_secret_env: source.auth_secret_env ?? '',
    enabled: source.enabled,
  }
}

function text(values: FormValues, name: string): string {
  const value = values[name]
  return typeof value === 'string' ? value.trim() : ''
}

function authMethod(value: string): string | null {
  return value && value !== NO_AUTH ? value : null
}

function nameRequest(
  values: FormValues,
  stored: string | null,
  displayNames: boolean,
): UpdateMCPSourceRequest {
  if (!displayNames) return { name: text(values, 'name') }
  const displayName = text(values, 'display_name')
  if (displayName) return { display_name: displayName }
  return stored ? { display_name: null } : {}
}

export function settingsRequest(
  values: FormValues,
  stored: string | null = null,
  displayNames: boolean = mcpDisplayNamesOn(),
): UpdateMCPSourceRequest {
  const stale = staleAuthMessage(values)
  if (stale) throw new Error(stale)
  const transport = text(values, 'transport') || 'stdio'
  const stdio = transport === 'stdio'
  return {
    ...nameRequest(values, stored, displayNames),
    transport,
    auth_method: authMethod(text(values, 'auth_method')),
    auth_secret_env: text(values, 'auth_secret_env') || null,
    scope: text(values, 'scope') || 'shared',
    connect_hint: text(values, 'connect_hint') || null,
    env: parseEnv(text(values, 'env')),
    enabled: values.enabled === true,
    command: stdio ? text(values, 'command') : null,
    args: stdio
      ? text(values, 'args')
          .split('\n')
          .map((arg) => arg.trim())
          .filter(Boolean)
      : null,
    url: stdio ? null : text(values, 'url'),
  }
}
