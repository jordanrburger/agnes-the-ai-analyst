import { describe, expect, it } from 'vitest'
import { bindingProblemText, notYetTouched, type PlacedIssue } from './problems'

describe('bindingProblemText', () => {
  it('names the used value and what to fill in', () => {
    expect(bindingProblemText('bindings.cfo.person', 'Fill this in.')).toBe(
      'Used values › Cfo: fill in a person.',
    )
    expect(bindingProblemText('bindings.close_agent.agent', 'Fill this in.')).toBe(
      'Used values › Close agent: fill in an agent.',
    )
  })

  it('keeps another problem’s own words after the name', () => {
    expect(
      bindingProblemText('bindings.cfo.role', "'CFO' is not a role address: use lead:<unit path>."),
    ).toBe("Used values › Cfo: 'CFO' is not a role address: use lead:<unit path>.")
  })

  it('leaves a problem outside the bindings alone', () => {
    expect(bindingProblemText('budget.usd', 'Fill this in.')).toBeNull()
  })
})

describe('notYetTouched', () => {
  const issue = (id: string, step: string | null, key: string): PlacedIssue => ({
    id,
    code: 'destination_missing',
    text: 'Pick or fill this in: the step cannot run without it.',
    node: step,
    step,
    key,
    atField: true,
  })

  it('holds back the problems of a step the person just added until its field is changed', () => {
    const placed = [
      issue('a', 'read_tool', 'input.connection'),
      issue('b', 'read_tool', 'input.tool'),
      issue('c', 'notify', 'input.channel'),
    ]
    const added = new Set(['read_tool'])
    expect([...notYetTouched(placed, added, [])]).toEqual(['a', 'b'])
    const touched = notYetTouched(placed, added, [
      { op: 'set', step: 'read_tool', field: 'input.tool', value: '' },
    ])
    expect([...touched]).toEqual(['a'])
    expect(notYetTouched(placed, new Set(), []).size).toBe(0)
  })
})
