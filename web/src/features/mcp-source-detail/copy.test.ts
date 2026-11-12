import { describe, expect, it } from 'vitest'
import {
  authLabel,
  endpointText,
  lastCheckLines,
  myConnectionText,
  myTestMessage,
  showsPerUserCoverage,
  showsVaultSecret,
  statusNotes,
  testMessage,
  toolCountText,
  vaultStatus,
} from './copy'
import type { MCPSourceDetail } from './types'

const BASE = {
  id: 's1',
  name: 'Linear',
  transport: 'http',
  url: 'https://mcp.example.com',
  command: null,
  args: [],
  auth_method: 'bearer',
  scope: 'shared',
  has_vault_secret: false,
  auth_secret_env: null,
  vault_secret_updated_at: null,
  per_user_secrets: [],
  possible_duplicate: false,
  url_policy_verdict: null,
} as unknown as MCPSourceDetail

const source = (patch: Partial<MCPSourceDetail>) => ({ ...BASE, ...patch }) as MCPSourceDetail

describe('mcp source detail copy', () => {
  it('labels the auth method and tool count', () => {
    expect(authLabel('')).toBe('No auth needed')
    expect(authLabel('oauth')).toBe('OAuth')
    expect(authLabel('custom')).toBe('custom')
    expect(toolCountText(1)).toBe('1 tool')
    expect(toolCountText(3)).toBe('3 tools')
  })

  it('describes the endpoint for http and stdio sources', () => {
    expect(endpointText(BASE)).toBe('https://mcp.example.com')
    expect(endpointText(source({ transport: 'stdio', command: 'npx', args: ['srv', '-y'] }))).toBe(
      'npx srv -y',
    )
    expect(endpointText(source({ transport: 'stdio', command: null }))).toBe('—')
  })

  it('reports where the shared secret comes from', () => {
    expect(
      vaultStatus(
        source({ has_vault_secret: true, vault_secret_updated_at: '2026-10-01T08:00:00Z' }),
      ),
    ).toEqual({
      text: 'Vault secret set (since 2026-10-01)',
      tone: 'ok',
    })
    expect(vaultStatus(source({ auth_secret_env: 'LINEAR_TOKEN' })).text).toBe(
      'Host env var (legacy): LINEAR_TOKEN',
    )
    expect(vaultStatus(BASE).text).toBe('No secret')
  })

  it('shows the vault form for bearer sources and coverage for per-user ones', () => {
    expect(showsVaultSecret(BASE)).toBe(true)
    expect(showsVaultSecret(source({ auth_method: 'oauth' }))).toBe(false)
    expect(showsPerUserCoverage(BASE)).toBe(false)
    expect(showsPerUserCoverage(source({ scope: 'per_user' }))).toBe(true)
    expect(showsPerUserCoverage(source({ scope: 'per_user', auth_method: 'oauth' }))).toBe(false)
  })

  it('notes a blocked URL only when it is refused, and a duplicate always', () => {
    const blocked = source({
      url_policy_verdict: { reasons: ['private address'] },
      possible_duplicate: true,
    } as Partial<MCPSourceDetail>)
    expect(statusNotes(blocked, false)).toHaveLength(1)
    expect(statusNotes(blocked, true)[0]).toContain('private address')
  })

  it('summarises the last check', () => {
    expect(lastCheckLines(undefined).status).toMatch(/needs Postgres/)
    const check = {
      available: true,
      checked_at: '2026-10-07T10:00:00Z',
      outcome: 'unreachable',
      ok_at: null,
      error: {
        at: '2026-10-07T10:00:00Z',
        phase: 'connect',
        class: 'ConnectError',
        http_status: 502,
        message: 'bad gateway',
      },
    } as unknown as MCPSourceDetail['last_check']
    const { status, lines } = lastCheckLines(check)
    expect(status).toBe('unreachable at 2026-10-07T10:00:00Z')
    expect(lines).toEqual([
      'Last OK: never',
      'Last error: 2026-10-07T10:00:00Z · phase connect · ConnectError · HTTP 502',
      'bad gateway',
    ])
  })

  it('turns test results into messages', () => {
    expect(testMessage({ ok: true, tool_count: 4 } as never)).toEqual({
      ok: true,
      message: 'OK — discovered 4 tool(s).',
    })
    expect(testMessage({ checked: false, blocked_reason: 'url policy' } as never).message).toBe(
      'Not checked — blocked by url policy.',
    )
    expect(testMessage({ ok: false, error: 'timeout' } as never).message).toBe('Failed: timeout')
    expect(myTestMessage({ ok: false, message: 'expired' } as never)).toEqual({
      ok: false,
      message: 'expired',
    })
  })

  it('describes the personal connection', () => {
    expect(
      myConnectionText({ has_secret: true, updated_at: '2026-10-01T00:00:00Z' } as never),
    ).toBe('Connected (since 2026-10-01)')
    expect(myConnectionText({ has_secret: false, updated_at: '2026-10-01' } as never)).toMatch(
      /expired/,
    )
    expect(myConnectionText({ has_secret: false } as never)).toMatch(/^Not connected/)
  })
})
