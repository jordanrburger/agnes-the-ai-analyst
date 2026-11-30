import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { MCP_SOURCE_COLUMNS } from './columns'
import type { MCPSource } from './types'

function source(patch: Partial<MCPSource>): MCPSource {
  return {
    id: 'src',
    name: 'src',
    enabled: true,
    tool_count: 1,
    enabled_tool_count: 1,
    auth_method: 'none',
    has_vault_secret: false,
    has_env_secret: false,
    has_credential: false,
    url_policy_verdict: null,
    last_check: { available: true, checked_at: new Date().toISOString(), outcome: 'reachable' },
    ...patch,
  } as unknown as MCPSource
}

function cellText(id: string, row: MCPSource): string {
  const column = MCP_SOURCE_COLUMNS.find((c) => c.id === id)!
  return render(<>{column.cell(row, new Set())}</>).container.textContent ?? ''
}

describe('MCP source columns', () => {
  it('leaves a ready, reachable source unmarked and keeps the age of its last check', () => {
    expect(cellText('status', source({}))).toBe('')
    expect(cellText('last_check', source({}))).toMatch(/^OK · /)
  })

  it('keeps the mark on a disabled source and a failed check', () => {
    expect(cellText('status', source({ enabled: false }))).toContain('Disabled')
    expect(
      cellText(
        'last_check',
        source({
          last_check: {
            available: true,
            checked_at: new Date().toISOString(),
            outcome: 'timeout',
          },
        } as Partial<MCPSource>),
      ),
    ).toContain('Failed')
  })
})
