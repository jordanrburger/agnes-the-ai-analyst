import { describe, expect, it } from 'vitest'

import { creatorLabel, lastCheckView, sourceStatus } from './status'
import type { MCPSource } from './types'

function source(patch: Partial<MCPSource>): MCPSource {
  return {
    id: 'src',
    name: 'src',
    enabled: true,
    tool_count: 0,
    enabled_tool_count: 0,
    auth_method: 'none',
    has_vault_secret: false,
    has_env_secret: false,
    has_credential: false,
    url_policy_verdict: null,
    ...patch,
  } as unknown as MCPSource
}

describe('sourceStatus', () => {
  it('says a token source with tools but no credential needs auth', () => {
    const s = source({ auth_method: 'bearer', tool_count: 3, enabled_tool_count: 3 })
    expect(sourceStatus(s).kind).toBe('needs-auth')
  })

  it('says a token source with tools and a credential is ready', () => {
    const s = source({
      auth_method: 'bearer',
      tool_count: 3,
      enabled_tool_count: 3,
      has_credential: true,
    })
    expect(sourceStatus(s).kind).toBe('ready')
  })

  it('counts a token read from the environment as a credential', () => {
    const s = source({
      auth_method: 'bearer',
      enabled_tool_count: 1,
      has_vault_secret: false,
      has_credential: true,
    })
    expect(sourceStatus(s).kind).toBe('ready')
  })

  it('says a per-user source with tools is ready per user, whatever the shared credential', () => {
    const s = source({ auth_method: 'bearer', scope: 'per_user', enabled_tool_count: 2 })
    expect(sourceStatus(s)).toMatchObject({ kind: 'per-user', label: 'Per user' })
  })

  it('does not call a source connected when every tool is disabled', () => {
    expect(sourceStatus(source({ tool_count: 4, enabled_tool_count: 0 })).kind).toBe('needs-setup')
  })

  it('says an OAuth source with tools is ready, since each person signs in on their own', () => {
    const s = source({ auth_method: 'oauth', tool_count: 2, enabled_tool_count: 2 })
    expect(sourceStatus(s).kind).toBe('ready')
  })

  it('puts disabled and a refused URL ahead of everything else', () => {
    expect(sourceStatus(source({ enabled: false, enabled_tool_count: 2 })).kind).toBe('disabled')
    const refused = source({
      enabled_tool_count: 2,
      url_policy_verdict: { verdict: 'would_refuse' } as MCPSource['url_policy_verdict'],
    })
    expect(sourceStatus(refused).kind).toBe('url-refused')
  })
})

const NOW = new Date('2026-10-08T12:00:00Z')

describe('lastCheckView', () => {
  it('never calls an enabled source with tools Connected when its last check failed', () => {
    const s = source({
      enabled_tool_count: 3,
      tool_count: 3,
      last_check: {
        available: true,
        checked_at: '2026-10-08T10:00:00Z',
        outcome: 'unreachable',
        ok_at: null,
        error: {
          at: '2026-10-08T10:00:00Z',
          phase: 'connect',
          class: 'ConnectError',
          http_status: null,
          message: 'refused',
        },
      },
    })
    expect(sourceStatus(s).label).not.toBe('Connected')
    expect(sourceStatus(s).label).toBe('Ready')
    expect(lastCheckView(s, NOW)).toMatchObject({
      text: 'Failed · 2 h ago — could not connect (ConnectError)',
      dot: 'destructive',
      title: 'refused',
    })
  })

  it('keeps the config badge and the last check independent', () => {
    const ok = source({
      enabled: false,
      last_check: {
        available: true,
        checked_at: '2026-10-08T11:55:00Z',
        outcome: 'reachable',
        ok_at: '2026-10-08T11:55:00Z',
        error: null,
      },
    })
    expect(sourceStatus(ok).kind).toBe('disabled')
    expect(lastCheckView(ok, NOW).text).toBe('OK · 5 min ago')
  })

  it('says Unavailable without Postgres and Not checked yet without an observation', () => {
    expect(lastCheckView(source({ last_check: { available: false } }), NOW).text).toBe(
      'Unavailable',
    )
    expect(
      lastCheckView(
        source({
          last_check: {
            available: true,
            checked_at: null,
            outcome: null,
            ok_at: null,
            error: null,
          },
        }),
        NOW,
      ).text,
    ).toBe('Not checked yet')
  })
})

describe('creatorLabel', () => {
  it('names a user, an agent with its funder, and unknown', () => {
    expect(
      creatorLabel(source({ created_by: { kind: 'user', id: 'u1', display: 'ada@example.com' } })),
    ).toBe('ada@example.com')
    expect(
      creatorLabel(
        source({
          created_by: {
            kind: 'agent',
            id: 'a1',
            display: 'buyer',
            funded_by: { id: 'u2', display: 'fin@example.com' },
          },
        }),
      ),
    ).toBe('agent buyer (funded by fin@example.com)')
    expect(creatorLabel(source({ created_by: null }))).toBe('unknown')
  })
})
