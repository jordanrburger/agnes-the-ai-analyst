import type { MCPSourceDetail, MCPSourceTestResult, MySecretStatus, MySecretTest } from './types'
import { pluralize } from '../../patterns/pluralize'

const AUTH_LABEL: Record<string, string> = {
  '': 'No auth needed',
  bearer: 'API token',
  oauth: 'OAuth',
}

export function authLabel(method: string | null | undefined): string {
  return AUTH_LABEL[method ?? ''] ?? method ?? ''
}

export function isOauth(source: MCPSourceDetail): boolean {
  return (source.auth_method ?? '') === 'oauth'
}

export function isPerUser(source: MCPSourceDetail): boolean {
  return (source.scope || 'shared') === 'per_user'
}

export function showsVaultSecret(source: MCPSourceDetail): boolean {
  return (source.auth_method ?? '').toLowerCase() === 'bearer' || source.has_vault_secret
}

export function showsPerUserCoverage(source: MCPSourceDetail): boolean {
  const applies = isPerUser(source) && (source.auth_method ?? '').toLowerCase() !== 'oauth'
  return applies || source.per_user_secrets.length > 0
}

export function day(iso: string | null | undefined): string {
  return iso ? iso.slice(0, 10) : ''
}

export function toolCountText(count: number): string {
  return pluralize(count, 'tool')
}

export function endpointText(source: MCPSourceDetail): string {
  if (source.transport === 'stdio') {
    if (!source.command) return '—'
    return source.args.length ? `${source.command} ${source.args.join(' ')}` : source.command
  }
  return source.url || '—'
}

function parsedHost(url: string): string {
  try {
    return new URL(url).host
  } catch {
    return url
  }
}

export function subtitleText(source: MCPSourceDetail): string {
  if (source.transport === 'stdio') {
    return source.command ? `stdio · ${source.command}` : 'stdio'
  }
  const url = source.url || ''
  const host = parsedHost(url)
  return host ? `${source.transport} · ${host}` : (source.transport ?? '')
}

export function settingsSummary(source: MCPSourceDetail): string {
  const target = source.transport === 'stdio' ? source.command : source.url
  return [source.transport, target, source.enabled ? 'Enabled' : 'Disabled']
    .filter((part): part is string => Boolean(part))
    .join(' · ')
}

export function vaultStatus(source: MCPSourceDetail): { text: string; tone: 'ok' | 'muted' } {
  if (source.has_vault_secret) {
    const since = source.vault_secret_updated_at
      ? ` (since ${day(source.vault_secret_updated_at)})`
      : ''
    return { text: `Vault secret set${since}`, tone: 'ok' }
  }
  if (source.auth_secret_env) {
    return { text: `Host env var (legacy): ${source.auth_secret_env}`, tone: 'muted' }
  }
  return { text: 'No secret', tone: 'muted' }
}

export function statusNotes(source: MCPSourceDetail, urlRefused: boolean): string[] {
  const lines: string[] = []
  const reasons = source.url_policy_verdict?.reasons ?? []
  if (urlRefused && reasons.length) {
    lines.push(
      `This source's URL is now blocked by the current connection policy: ${reasons.join('; ')}.`,
    )
  }
  if (source.possible_duplicate) {
    lines.push(
      "Another connected source has the same endpoint as this one — nothing is merged automatically; compare the two and remove the one you don't need.",
    )
  }
  return lines
}

export type LastCheck = MCPSourceDetail['last_check']

export function lastCheckLines(check: LastCheck): { status: string; lines: string[] } {
  const lines: string[] = []
  let status: string
  if (!check || !check.available) {
    status = 'Unavailable — keeping a last check needs Postgres.'
  } else if (!check.checked_at) {
    status = 'Not checked yet.'
  } else {
    const ok = check.outcome === 'reachable'
    status = `${ok ? 'OK' : check.outcome} at ${check.checked_at}`
    lines.push(`Last OK: ${check.ok_at || 'never'}`)
  }
  const error = check?.error
  if (error) {
    const label =
      check?.outcome === 'reachable'
        ? 'Last error (before the latest successful check)'
        : 'Last error'
    const http = error.http_status ? ` · HTTP ${error.http_status}` : ''
    lines.push(`${label}: ${error.at} · phase ${error.phase} · ${error.class}${http}`)
    if (error.message) lines.push(error.message)
  }
  return { status, lines }
}

export function testMessage(result: MCPSourceTestResult): { ok: boolean; message: string } {
  if (result.checked === false) {
    return { ok: false, message: `Not checked — blocked by ${result.blocked_reason || 'policy'}.` }
  }
  if (result.ok) return { ok: true, message: `OK — discovered ${result.tool_count} tool(s).` }
  return { ok: false, message: `Failed: ${result.error || 'unknown error'}` }
}

export function myTestMessage(result: MySecretTest): { ok: boolean; message: string } {
  if (result.ok) {
    return { ok: true, message: `OK — ${result.tool_count} tool(s) visible under your credential` }
  }
  return { ok: false, message: result.message }
}

export type MyConnectionState = 'connected' | 'expired' | 'none'

export function myConnectionState(status: MySecretStatus): MyConnectionState {
  if (status.has_secret) return 'connected'
  if (status.updated_at) return 'expired'
  return 'none'
}

export function myConnectionText(status: MySecretStatus): string {
  const state = myConnectionState(status)
  if (state === 'connected') {
    const since = status.updated_at ? ` (since ${day(status.updated_at)})` : ''
    const expiry = status.expires_at ? `, expires ${day(status.expires_at)}` : ''
    return `Connected${since}${expiry}`
  }
  if (state === 'expired') return 'Connection expired — reconnect or disconnect'
  return 'Not connected — Introspect will run without your credential'
}

export function oauthClientSecretText(hasSecret: boolean): string {
  return hasSecret ? 'set (confidential client)' : 'none (public/PKCE-only client)'
}

export const MEMBER_ACCESS_OFF =
  'Not enabled for anyone yet, so nobody can connect. Edit to choose who gets it.'

export const writesText = (allowed: boolean) =>
  allowed ? 'Write tools are allowed.' : 'Write tools are off.'
