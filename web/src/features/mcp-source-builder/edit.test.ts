import { describe, expect, it, vi } from 'vitest'
import type { McpSourceBuilderApi } from './api'
import { EMPTY_DRAFT } from './draft'
import {
  editBlocker,
  isEdited,
  loadBaseline,
  memberAccessUnsaved,
  saveEdit,
  type EditBaseline,
} from './edit'

const tool = (name: string, enabled: boolean) => ({
  name,
  description: null,
  inputSchema: null,
  readOnly: true,
  enabled,
})

const baseline: EditBaseline = {
  id: 'crm',
  name: 'crm',
  url: 'https://crm.example/mcp',
  draft: {
    ...EMPTY_DRAFT,
    name: 'crm',
    url: 'https://crm.example/mcp',
    auth_method: 'bearer',
    auth_decided: true,
    introspected: true,
    tool_names: ['search', 'update', 'old'],
  },
  tools: [tool('search', true), tool('update', false), tool('old', true)],
  toolIds: new Map([
    ['search', { toolId: 'crm__search', enabled: true }],
    ['update', { toolId: 'crm__update', enabled: false }],
    ['old', { toolId: 'crm__old', enabled: true }],
  ]),
  groupIds: ['g1', 'g2'],
  partialGroupIds: [],
  memberAccess: { enabled: false, groupIds: [], allowWrites: false },
  hasOAuthClient: false,
}

function fakeClient() {
  return {
    update: vi.fn(async () => ({})),
    setSecret: vi.fn(async () => ({})),
    registerTool: vi.fn(async () => {}),
    setToolEnabled: vi.fn(async () => {}),
    grantGroup: vi.fn(async () => {}),
    revokeGroup: vi.fn(async () => {}),
    setMemberAccess: vi.fn(async () => ({})),
    clearMemberAccess: vi.fn(async () => ({})),
    registerOAuthClient: vi.fn(async () => ({})),
  }
}

describe('saveEdit', () => {
  it('saves only what changed: new tools registered, switched tools toggled, groups diffed', async () => {
    const client = fakeClient()
    const url = await saveEdit(client as unknown as McpSourceBuilderApi, baseline, {
      draft: { ...baseline.draft, tool_names: ['search', 'update', 'fresh'] },
      secret: '',
      tools: [tool('search', false), tool('update', true), tool('fresh', true)],
      groupIds: ['g2', 'g3'],
    })
    expect(url).toBe('/admin/mcp-sources/crm')
    expect(client.registerTool).toHaveBeenCalledTimes(1)
    expect(client.registerTool).toHaveBeenCalledWith('crm', tool('fresh', true))
    expect(client.setToolEnabled.mock.calls).toEqual([
      ['crm__search', false],
      ['crm__update', true],
    ])
    expect(client.grantGroup.mock.calls).toEqual([['crm', 'g3']])
    expect(client.revokeGroup.mock.calls).toEqual([['crm', 'g1']])
    expect(client.setSecret).not.toHaveBeenCalled()
    expect(client.update).not.toHaveBeenCalled()
  })

  it('a renamed source updates its connection once', async () => {
    const client = fakeClient()
    await saveEdit(client as unknown as McpSourceBuilderApi, baseline, {
      draft: { ...baseline.draft, name: 'crm_eu' },
      secret: '',
      tools: baseline.tools,
      groupIds: baseline.groupIds,
    })
    expect(client.update).toHaveBeenCalledTimes(1)
    expect(client.registerTool).not.toHaveBeenCalled()
  })

  it('a source with no tools can be renamed without a new connection check', () => {
    const toolless = { ...baseline, draft: { ...baseline.draft, introspected: false } }
    expect(editBlocker(toolless, { ...toolless.draft, name: 'crm_eu' })).toBeNull()
    expect(
      editBlocker(toolless, { ...toolless.draft, url: 'https://other.example/mcp' }),
    ).not.toBeNull()
  })

  it('a retry against the refreshed baseline does not register or grant twice', async () => {
    const client = fakeClient()
    const refreshed: EditBaseline = {
      ...baseline,
      toolIds: new Map([...baseline.toolIds, ['fresh', { toolId: 'crm__fresh', enabled: true }]]),
      groupIds: ['g1', 'g2', 'g3'],
    }
    await saveEdit(client as unknown as McpSourceBuilderApi, refreshed, {
      draft: baseline.draft,
      secret: '',
      tools: [...baseline.tools, tool('fresh', true)],
      groupIds: ['g1', 'g2', 'g3'],
    })
    expect(client.registerTool).not.toHaveBeenCalled()
    expect(client.grantGroup).not.toHaveBeenCalled()
  })

  it('an OAuth source whose member access cannot be read does not open', async () => {
    const client = {
      source: vi.fn(async () => ({ id: 'crm', name: 'crm', auth_method: 'oauth', tools: [] })),
      memberAccess: vi.fn(async () => {
        throw new Error('boom')
      }),
    }
    await expect(loadBaseline(client as unknown as McpSourceBuilderApi, 'crm')).rejects.toThrow(
      'boom',
    )
  })

  it('a per-user source registered before Member Access saves the groups it shows as its Member Access', async () => {
    const legacy: EditBaseline = {
      ...baseline,
      draft: { ...baseline.draft, auth_method: 'oauth', introspected: false, tool_names: [] },
      tools: [],
      toolIds: new Map(),
      groupIds: ['everyone'],
      hasOAuthClient: true,
    }
    const input = { draft: legacy.draft, secret: '', tools: [], groupIds: ['everyone'] }
    expect(isEdited(legacy, input)).toBe(false)
    expect(memberAccessUnsaved(legacy, input)).toBe(true)
    expect(memberAccessUnsaved(baseline, { ...input, draft: baseline.draft })).toBe(false)
    expect(
      memberAccessUnsaved(
        { ...legacy, memberAccess: { ...legacy.memberAccess, enabled: true } },
        input,
      ),
    ).toBe(false)
    const client = fakeClient()
    const url = await saveEdit(client as unknown as McpSourceBuilderApi, legacy, input)
    expect(client.setMemberAccess.mock.calls).toEqual([['crm', ['everyone'], false]])
    expect(client.revokeGroup).not.toHaveBeenCalled()
    expect(client.clearMemberAccess).not.toHaveBeenCalled()
    expect(url).toBe('/api/mcp/sources/crm/oauth/authorize?origin=admin')
  })

  it('an untouched source is not edited', () => {
    expect(
      isEdited(baseline, {
        draft: baseline.draft,
        secret: '',
        tools: baseline.tools,
        groupIds: ['g2', 'g1'],
      }),
    ).toBe(false)
  })
})
