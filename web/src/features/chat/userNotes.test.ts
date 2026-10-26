import { describe, expect, it } from 'vitest'
import type { ToolPart } from './model'
import { noteFromTool } from './userNotes'

const envelope = (payload: object) =>
  JSON.stringify({ content: [{ type: 'text', text: JSON.stringify(payload) }] })

describe('memory note proposals', () => {
  it('reads a remember result wrapped in a JSON-string MCP envelope', () => {
    const note = noteFromTool(
      {
        type: 'tool',
        tool: 'mcp__host__remember',
        tool_use_id: 't1',
        state: 'output-available',
        args: { content: 'Report volumes in hectolitres.', origin: 'stated' },
        result: envelope({ ok: true, id: 'n1', agent_id: 'a1', status: 'pending', replaces: null }),
      },
      false,
    )
    expect(note).toMatchObject({
      id: 'n1',
      agentId: 'a1',
      content: 'Report volumes in hectolitres.',
    })
  })

  it('ignores a failed or malformed result', () => {
    const part: ToolPart = {
      type: 'tool',
      tool: 'remember',
      tool_use_id: 't2',
      state: 'output-available',
      args: {},
    }
    expect(
      noteFromTool({ ...part, result: envelope({ ok: false, id: 'n1', agent_id: 'a1' }) }, false),
    ).toBeNull()
    expect(
      noteFromTool(
        { ...part, result: envelope({ ok: true, id: 'bad id', agent_id: 'a1' }) },
        false,
      ),
    ).toBeNull()
  })
})
