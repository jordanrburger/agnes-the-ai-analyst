import { describe, expect, it } from 'vitest'
import type { ToolPart } from '../chat/model'
import { connectTargetsOf } from './NotConnectedCards'

const notConnected = (id: string, label: string, source: string): ToolPart =>
  ({
    type: 'tool',
    tool_use_id: id,
    tool: 'mcp__linear__search_issues',
    args: {},
    state: 'output-available',
    result: `You are not connected to '${label}'. Open /settings/connections?source=${source} to connect.`,
  }) as unknown as ToolPart

describe('connectTargetsOf', () => {
  it('lists each missing connection once', () => {
    const targets = connectTargetsOf([
      notConnected('a', 'Linear', 'linear'),
      notConnected('b', 'Linear', 'linear'),
      notConnected('c', 'Salesforce', 'sf.prod'),
    ])
    expect(targets.map((target) => target.sourceId)).toEqual(['linear', 'sf.prod'])
  })
})
