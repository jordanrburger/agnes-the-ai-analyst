import { describe, expect, it } from 'vitest'

import { sourceStatus } from './status'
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

  it('says a token source with tools and a credential is connected', () => {
    const s = source({
      auth_method: 'bearer',
      tool_count: 3,
      enabled_tool_count: 3,
      has_credential: true,
    })
    expect(sourceStatus(s).kind).toBe('connected')
  })

  it('counts a token read from the environment as a credential', () => {
    const s = source({
      auth_method: 'bearer',
      enabled_tool_count: 1,
      has_vault_secret: false,
      has_credential: true,
    })
    expect(sourceStatus(s).kind).toBe('connected')
  })

  it('says a per-user source with tools is ready per user, whatever the shared credential', () => {
    const s = source({ auth_method: 'bearer', scope: 'per_user', enabled_tool_count: 2 })
    expect(sourceStatus(s)).toMatchObject({ kind: 'per-user', label: 'Per user' })
  })

  it('does not call a source connected when every tool is disabled', () => {
    expect(sourceStatus(source({ tool_count: 4, enabled_tool_count: 0 })).kind).toBe('needs-setup')
  })

  it('says an OAuth source with tools is connected, since each person signs in on their own', () => {
    const s = source({ auth_method: 'oauth', tool_count: 2, enabled_tool_count: 2 })
    expect(sourceStatus(s).kind).toBe('connected')
  })

  it('puts disabled and a refused URL ahead of everything else', () => {
    expect(sourceStatus(source({ enabled: false, enabled_tool_count: 2 })).kind).toBe('disabled')
    const refused = source({
      enabled_tool_count: 2,
      url_policy_verdict: { verdict: 'would_refuse' } as MCPSource['url_policy_verdict'],
    })
    expect(sourceStatus(refused).kind).toBe('error')
  })
})
