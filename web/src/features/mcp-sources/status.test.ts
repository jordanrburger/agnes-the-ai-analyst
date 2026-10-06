import { describe, expect, it } from 'vitest'

import { sourceStatus } from './status'
import type { MCPSource } from './types'

function source(patch: Partial<MCPSource>): MCPSource {
  return {
    id: 'src',
    name: 'src',
    enabled: true,
    tool_count: 0,
    auth_method: 'none',
    has_vault_secret: false,
    has_env_secret: false,
    url_policy_verdict: null,
    ...patch,
  } as unknown as MCPSource
}

describe('sourceStatus', () => {
  it('says a token source with tools but no token in the vault needs auth', () => {
    expect(sourceStatus(source({ auth_method: 'bearer', tool_count: 3 })).kind).toBe('needs-auth')
  })

  it('says a token source with tools and a token is connected', () => {
    const s = source({ auth_method: 'bearer', tool_count: 3, has_vault_secret: true })
    expect(sourceStatus(s).kind).toBe('connected')
  })

  it('says a token source whose token comes from the server environment is connected', () => {
    const s = source({ auth_method: 'bearer', tool_count: 3, has_env_secret: true })
    expect(sourceStatus(s).kind).toBe('connected')
  })

  it('says an OAuth source with tools is connected, since each person signs in on their own', () => {
    expect(sourceStatus(source({ auth_method: 'oauth', tool_count: 2 })).kind).toBe('connected')
  })

  it('puts disabled and a refused URL ahead of everything else', () => {
    expect(sourceStatus(source({ enabled: false, tool_count: 2 })).kind).toBe('disabled')
    const refused = source({
      tool_count: 2,
      url_policy_verdict: { verdict: 'would_refuse' } as MCPSource['url_policy_verdict'],
    })
    expect(sourceStatus(refused).kind).toBe('error')
  })
})
