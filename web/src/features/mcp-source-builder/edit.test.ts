import { describe, expect, it, vi } from 'vitest'
import type { McpSourceBuilderApi } from './api'
import { EMPTY_DRAFT } from './draft'
import { isEdited, saveEdit, type EditBaseline } from './edit'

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
