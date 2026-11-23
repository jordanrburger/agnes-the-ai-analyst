import { describe, expect, it } from 'vitest'
import type { MessagePart } from './model'
import { isSilentTool, resultSegments, segmentsOf } from './segments'

const tool = (id: string, name: string): MessagePart => ({
  type: 'tool',
  tool: name,
  tool_use_id: id,
  state: 'input-available',
  args: {},
})

describe('segments', () => {
  it('hides readiness checks from the first frame', () => {
    expect(isSilentTool('mcp__agnes__server_info')).toBe(true)
    expect(isSilentTool('mcp__agnes__whoami')).toBe(true)
    expect(segmentsOf([tool('a', 'mcp__agnes__server_info')])).toEqual([])
  })

  it('keeps real steps around a hidden check', () => {
    const segments = segmentsOf([
      tool('a', 'mcp__agnes__server_info'),
      tool('b', 'mcp__agnes__query'),
      { type: 'text', text: 'Done.' },
    ])
    expect(segments.map((segment) => segment.kind)).toEqual(['steps', 'text'])
  })

  it.each([
    [
      ['Checking the docs.', 'query', 'Need the op format.', 'query', 'Proposed two steps.'],
      ['steps', 'steps', 'Proposed two steps.'],
    ],
    [
      ['Checking the docs.', 'query', 'Need the op format.', 'query'],
      ['steps', 'Need the op format.', 'steps'],
    ],
    [['Just an answer.'], ['Just an answer.']],
  ])('keeps only the result of a designer turn from %j', (shape, expected) => {
    const parts: MessagePart[] = shape.map((item, index) =>
      item === 'query' ? tool(String(index), 'mcp__agnes__query') : { type: 'text', text: item },
    )
    expect(
      resultSegments(segmentsOf(parts)).map((segment) =>
        segment.kind === 'text' ? segment.text : segment.kind,
      ),
    ).toEqual(expected)
  })
})
