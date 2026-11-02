import { beforeEach, describe, expect, it } from 'vitest'
import { EMPTY_DRAFT } from './draft'
import { discardMcpDraft, readMcpDraft, writeMcpDraft } from './storedDraft'

beforeEach(() => window.localStorage.clear())

const checked = {
  ...EMPTY_DRAFT,
  name: 'acme_crm',
  url: 'https://mcp.example.com',
  introspected: true,
}

function roundTrip(draft: typeof EMPTY_DRAFT, savedId: string | null = null) {
  writeMcpDraft({ draft, tools: [], groupIds: [], messages: [], savedId })
  return readMcpDraft()
}

describe('the stored MCP builder draft', () => {
  it('asks for the connection check again when its pasted token could not be kept', () => {
    expect(roundTrip({ ...checked, auth_method: 'bearer' })?.draft.introspected).toBe(false)
    expect(
      roundTrip({ ...checked, auth_method: 'bearer', auth_secret_env: 'CRM_TOKEN' })?.draft
        .introspected,
    ).toBe(true)
    expect(roundTrip({ ...checked, auth_method: 'none' })?.draft.introspected).toBe(true)
  })

  it('keeps the id of a partly saved source, so a retry finishes that source', () => {
    expect(roundTrip(checked, 'src-1')?.savedId).toBe('src-1')
    discardMcpDraft()
    expect(readMcpDraft()).toBeNull()
  })
})
