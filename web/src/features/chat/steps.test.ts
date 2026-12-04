import { describe, expect, it } from 'vitest'
import type { ToolPart } from './model'
import {
  CARD_STEP,
  groupFooter,
  MISSING_TABLE_STEP,
  partLabels,
  runHeader,
  runLabel,
  stepRowGroups,
  WAITING_FOR_OK,
} from './steps'

const part = (id: string, overrides: Partial<ToolPart> = {}): ToolPart => ({
  type: 'tool',
  tool: 'mcp__agnes__knowledge_search',
  tool_use_id: id,
  state: 'output-available',
  args: {},
  ...overrides,
})

const graphOff = (id: string) =>
  part(id, {
    tool: 'mcp__agnes__graph_search',
    args: { q: id },
    state: 'output-error',
    result: "Error executing tool graph_search: 404: {'error': 'graph_disabled'}",
  })

describe('run header', () => {
  it('splits the failures off the finished summary so they can read amber', () => {
    const parts = [graphOff('a'), graphOff('b'), part('c'), part('d')]
    expect(runHeader(parts, false, 0, true)).toEqual({
      label: '4 steps',
      problem: "2 didn't work",
    })
    expect(runLabel(parts, false, 0, true)).toBe("4 steps · 2 didn't work")
  })

  it('keeps one failed step in the same grammar', () => {
    expect(runHeader([graphOff('a')], false, 0, true)).toEqual({
      label: 'Looked through company knowledge',
      problem: "didn't work",
    })
  })

  it('says it waits for an OK below', () => {
    const waiting = part('w', { tool: 'Bash', state: 'input-available', approval: 'waiting' })
    expect(runHeader([waiting], true, 0, false)).toEqual({ label: WAITING_FOR_OK, problem: '' })
    expect(WAITING_FOR_OK).toBe('Waiting for your OK below')
  })

  it('reads a change handed to the admin change card as asked, not as failed', () => {
    const card = part('c', {
      tool: 'mcp__agnes-foundation__admin_knowledge_digest_delete',
      state: 'output-available',
      result:
        '409 Conflict — This admin change waits for the person on a card. (admin_change_waiting_on_card)',
    })
    expect(runHeader([card], false, 0, false)).toEqual({ label: CARD_STEP, problem: '' })
    expect(runLabel([part('a'), card], false, 0, false)).toBe('2 steps')
    expect(groupFooter([part('a'), card], false)).toBeNull()
  })

  it('moves the ask-again sentence into the group once the run is done', () => {
    expect(groupFooter([graphOff('a'), part('b')], false)).toMatch(/^Some of these steps/)
    expect(groupFooter([graphOff('a')], true)).toBeNull()
    expect(groupFooter([part('a')], false)).toBeNull()
  })
})

describe('step labels', () => {
  it('never names a table that is not there', () => {
    const missing = part('m', {
      tool: 'Bash',
      args: { command: 'agnes query "SELECT * FROM nope"' },
      state: 'output-error',
      result: 'Catalog Error: Table with name nope does not exist!',
    })
    expect(partLabels(missing).past).toBe(MISSING_TABLE_STEP)
    expect(runLabel([missing], false, 0, true)).toBe(`${MISSING_TABLE_STEP} · didn't work`)
    expect(partLabels({ ...missing, state: 'output-available', result: '' }).past).toBe(
      'Looked up nope',
    )
  })
})

describe('step rows', () => {
  it('collapses identical neighbouring rows into one with a count', () => {
    const groups = stepRowGroups([graphOff('a'), graphOff('b'), part('c'), part('d')], false)
    expect(groups.map((group) => group.parts.length)).toEqual([2, 2])
  })

  it('keeps running and different rows apart', () => {
    const running = part('r', { state: 'input-available' })
    const groups = stepRowGroups([graphOff('a'), part('b'), running], true)
    expect(groups.map((group) => group.parts.length)).toEqual([1, 1, 1])
  })
})
