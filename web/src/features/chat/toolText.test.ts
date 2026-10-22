import { describe, expect, it } from 'vitest'
import { MASKED } from './secretMask'
import { argsText, resultView } from './toolText'
import type { ToolPart } from './model'
import { runLabel } from './steps'
import { stripTrailerFences } from './trailerFences'

describe('tool step text', () => {
  it('masks credentials in arguments, header maps and curl headers', () => {
    const args = argsText({
      headers: { Authorization: 'Bearer abc', Accept: 'json' },
      command: "curl -H 'X-Api-Key: s3cret' https://x",
    })
    expect(args).not.toContain('abc')
    expect(args).not.toContain('s3cret')
    expect(args).toContain(MASKED)
    expect(args).toContain('json')
  })

  it('previews a columns-and-rows result and a markdown table as a table', () => {
    expect(resultView({ columns: ['week', 'n'], rows: [['W1', 3]] })).toMatchObject({
      kind: 'table',
      markdown: '| week | n |\n| --- | --- |\n| W1 | 3 |',
    })
    expect(resultView('| a |\n|---|\n| 1 |').kind).toBe('table')
    const secret = resultView({ columns: ['line'], rows: [['Authorization: Bearer x']] })
    expect(JSON.stringify(secret)).not.toContain('Bearer x')
    expect(resultView('plain text')).toEqual({ kind: 'text', text: 'plain text' })
  })

  it('counts a retry against one failure only', () => {
    const fail = (id: string): ToolPart => ({
      type: 'tool',
      tool: 'query',
      tool_use_id: id,
      state: 'output-error',
      args: {},
    })
    const ok: ToolPart = {
      type: 'tool',
      tool: 'query',
      tool_use_id: 'c',
      state: 'output-available',
      args: {},
    }
    expect(runLabel([fail('a'), fail('b'), ok], false, 0, true)).toBe(
      '3 steps · 1 retried · 1 failed',
    )
  })

  it('takes trailer fences out of the visible answer', () => {
    const stripped = stripTrailerFences('Answer.\n\n```next_actions\n- More\n```\n')
    expect(stripped).toContain('Answer.')
    expect(stripped).not.toContain('next_actions')
    expect(stripTrailerFences('Keep ```sources\nopen')).toBe('Keep ```sources\nopen')
  })
})
