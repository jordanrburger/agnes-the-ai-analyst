import { describe, expect, it } from 'vitest'
import type { ToolPart } from './model'
import { noteFromTool, notesOf } from './userNotes'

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

  it('shows the note a docker-sandbox chat proposed for everyone after a refused first call', () => {
    const remember = (id: string, args: Record<string, string>, result: object): ToolPart => ({
      type: 'tool',
      tool: 'mcp__agnes-foundation__remember',
      tool_use_id: id,
      state: 'output-available',
      args,
      result: JSON.stringify(result, null, 2),
    })
    const notes = notesOf({
      id: 'm1',
      persistedId: 'm1',
      role: 'assistant',
      parts: [
        remember(
          't1',
          {
            scope: 'organization',
            origin: 'stated',
            content: 'Our fiscal year starts in July.',
            replaces: 'mem_1',
          },
          { ok: false, code: 'invalid_organization_note', hint: 'Never replaces a note.' },
        ),
        remember(
          't2',
          {
            scope: 'organization',
            origin: 'stated',
            content: 'Our fiscal year starts in July, not in January.',
          },
          {
            ok: true,
            id: 'n2',
            status: 'pending',
            replaces: null,
            flags: [],
            scope: 'organization',
            can_suggest: true,
            agent_id: 'a1',
          },
        ),
      ],
    })
    expect(notes).toHaveLength(1)
    expect(notes[0]).toMatchObject({
      id: 'n2',
      scope: 'organization',
      canSuggest: true,
      replaces: null,
      reloaded: true,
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
