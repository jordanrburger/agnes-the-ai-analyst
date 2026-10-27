import { describe, expect, it } from 'vitest'
import { CONDITION_FALLBACK, describeCondition } from './conditions'

const said = (expression: string) => describeCondition(expression).text

describe('describeCondition', () => {
  it('says a yes or no answer in words, with the step by its title', () => {
    expect(said('$read.output.problem == true')).toBe('problem from Read is yes')
    expect(said('$read.output.problem == false')).toBe('problem from Read is no')
  })

  it('says each comparison as words', () => {
    expect(said('$check.output.count == 3')).toBe('count from Check is 3')
    expect(said('$check.output.count != 3')).toBe('count from Check is not 3')
    expect(said('$check.output.count > 3')).toBe('count from Check is more than 3')
    expect(said('$check.output.count >= 3')).toBe('count from Check is at least 3')
    expect(said('$check.output.count < 3')).toBe('count from Check is less than 3')
    expect(said('$check.output.count <= 3')).toBe('count from Check is at most 3')
    expect(said("$check.output.kind == 'refund'")).toBe('kind from Check is “refund”')
  })

  it('says empty and set, and negation', () => {
    expect(said('$check.output.note == null')).toBe('note from Check is empty')
    expect(said('$check.output.note != null')).toBe('note from Check is not empty')
    expect(said('$check.output.note')).toBe('note from Check is set')
    expect(said('!$check.output.note')).toBe('note from Check is not set')
    expect(said('not ($check.output.a == 1)')).toBe('not (a from Check is 1)')
  })

  it('names a nested field and a field of the run or a binding', () => {
    expect(said('$read.output.customer.tier_name == "gold"')).toBe(
      'customer tier name from Read is “gold”',
    )
    expect(said('$run.trigger == "manual"')).toBe('trigger from this run is “manual”')
    expect(said('$bindings.lead')).toBe('lead is set')
    expect(said('$read.output')).toBe('the result of Read is set')
  })

  it('joins conditions with and and or, grouping where needed', () => {
    expect(said('$a.output.x == true && $b.output.y > 2')).toBe(
      'x from A is yes and y from B is more than 2',
    )
    expect(said('$a.output.x == true or ($b.output.y == 1 and $c.output.z == 2)')).toBe(
      'x from A is yes or (y from B is 1 and z from C is 2)',
    )
  })

  it('falls back to a generic sentence and keeps the exact text', () => {
    for (const bad of ['', 'foo bar', '$a.output.x ==', '($a.output.x', '$a == #']) {
      expect(describeCondition(bad)).toEqual({ text: CONDITION_FALLBACK, exact: bad })
    }
    expect(describeCondition('$a.output.x == true').exact).toBe('$a.output.x == true')
  })
})
