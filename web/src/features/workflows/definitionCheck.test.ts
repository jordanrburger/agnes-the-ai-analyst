import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import {
  definitionProblems,
  issueText,
  lineOfPath,
  emptyDraft,
  staleBaseHead,
  unreadableYaml,
} from './definitionCheck'

const DEFINITION = [
  'workflow: weekly-costs',
  'goal: "Tell finance about cost jumps"',
  'trigger: manual',
  'bindings:',
  '  writer: {agent: default}',
  'do:',
  '  - draft:',
  '      agent: $bindings.writer',
  '      task: |',
  '        call: not a key',
  '      output_schema: {text: string}',
  '  - send:',
  '      call: nope.tool',
  '      input: {}',
].join('\n')

describe('lineOfPath', () => {
  it('finds a step key inside a list item', () => {
    expect(lineOfPath(DEFINITION, 'do[1].send.call')).toBe(13)
    expect(lineOfPath(DEFINITION, 'do[0].draft.output_schema')).toBe(11)
  })

  it('skips block scalar text that looks like a key', () => {
    expect(lineOfPath(DEFINITION, 'do[0].draft.call')).toBe(7)
  })

  it('falls back to the deepest line it found', () => {
    expect(lineOfPath(DEFINITION, 'bindings.writer.agent')).toBe(5)
    expect(lineOfPath(DEFINITION, '(root)')).toBeNull()
    expect(lineOfPath(DEFINITION, 'budget.usd')).toBeNull()
  })

  it('reads list items written at the parent key column', () => {
    expect(lineOfPath('do:\n- a:\n    x: 1\n- b:\n    y: 2\n', 'do[1].b.y')).toBe(5)
  })
})

describe('problem text', () => {
  it('names the line and the path', () => {
    expect(
      issueText(DEFINITION, { code: 'unknown_action', path: 'do[1].send.call', message: 'no' }),
    ).toBe('Line 13 (do[1].send.call): no')
    expect(issueText(DEFINITION, { code: 'schema', path: '(root)', message: 'whole' })).toBe(
      'whole',
    )
    expect(
      issueText(DEFINITION, {
        code: 'schema',
        path: '(root)',
        message: "'goal' is a required property",
      }),
    ).toBe('goal is missing')
  })

  it('turns a YAML parser message into a line and column', () => {
    expect(
      unreadableYaml(
        'not valid YAML: mapping values are not allowed here\n  in "<unicode string>", line 2, column 8:\n    goal: x: y\n           ^',
      ),
    ).toBe(
      'Line 2, column 8 is not valid YAML (mapping values are not allowed here). Check the indentation, colons and quotes there.',
    )
  })

  it('reads problems from a refused save and a stale base', () => {
    const invalid = new ApiError('x', 422, [], {
      error: 'invalid_definition',
      errors: [{ code: 'c', path: 'do[1].send', message: 'bad' }],
    })
    expect(definitionProblems(invalid, DEFINITION)).toEqual(['Line 12 (do[1].send): bad'])
    expect(definitionProblems(new ApiError('x', 500), DEFINITION)).toBeNull()
    expect(
      staleBaseHead(new ApiError('x', 409, [], { error: 'base_not_head', head_version: 4 })),
    ).toBe(4)
  })

  it('puts a short goal on the goal line and a long one in the description', () => {
    expect(emptyDraft('Check costs: weekly', 'check-costs')).toBe(
      'workflow: "check-costs"\ngoal: "Check costs: weekly"\ntrigger: manual\ndo: []\n',
    )
    expect(emptyDraft('g', '2026')).toContain('workflow: "2026"')
    const long = emptyDraft('x'.repeat(501), 'x')
    expect(long).toContain('goal: "Say in one sentence')
    expect(long).toContain(`description: "${'x'.repeat(501)}"`)
  })
})
