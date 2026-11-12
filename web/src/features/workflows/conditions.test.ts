import { describe, expect, it } from 'vitest'
import { CONDITION_FALLBACK, describeCondition } from './conditions'

const said = (expression: string) => describeCondition(expression).text

describe('describeCondition', () => {
  it('says a yes or no answer as the step and the thing found', () => {
    expect(said('$read.output.problem == true')).toBe('Read: problem')
    expect(said('$read.output.problem == false')).toBe('Read: no problem')
    expect(said('$read.output.problem != true')).toBe('Read: no problem')
    expect(said('$read.output.problem != false')).toBe('Read: problem')
  })

  it('says each comparison as words', () => {
    expect(said('$check.output.score == 3')).toBe('Check: score is 3')
    expect(said('$check.output.score != 3')).toBe('Check: score is not 3')
    expect(said('$check.output.score > 5')).toBe('Check: score is more than 5')
    expect(said('$check.output.score >= 5')).toBe('Check: score is at least 5')
    expect(said('$check.output.score < 5')).toBe('Check: score is less than 5')
    expect(said('$check.output.score <= 5')).toBe('Check: score is at most 5')
    expect(said("$check.output.status == 'Done'")).toBe('Check: status is Done')
  })

  it('says a missing and a present value, and negation', () => {
    expect(said('$check.output.status == null')).toBe('Check: no status')
    expect(said('$check.output.status != null')).toBe('Check: has status')
    expect(said('$check.output.status')).toBe('Check: status')
    expect(said('!$check.output.status')).toBe('Check: no status')
    expect(said('not ($check.output.a == 1)')).toBe('not (Check: a is 1)')
  })

  it('names a nested field, and calls run and binding values Input', () => {
    expect(said('$read.output.customer.tier_name == "gold"')).toBe(
      'Read: customer tier name is gold',
    )
    expect(said('$run.region == "EU"')).toBe('Input: region is EU')
    expect(said('$bindings.region == "EU"')).toBe('Input: region is EU')
    expect(said('$read.output')).toBe('Read: result')
  })

  it('joins conditions with and and or, grouping where needed', () => {
    expect(said('$a.output.x == true && $b.output.y > 2')).toBe('A: x and B: y is more than 2')
    expect(said('$a.output.x == true or ($b.output.y == 1 and $c.output.z == 2)')).toBe(
      'A: x or (B: y is 1 and C: z is 2)',
    )
  })

  it('falls back to a generic sentence and keeps the exact text', () => {
    for (const bad of ['', 'foo bar', '$a.output.x ==', '($a.output.x', '$a == #']) {
      expect(describeCondition(bad)).toEqual({ text: CONDITION_FALLBACK, exact: bad })
    }
    expect(describeCondition('$a.output.x == true').exact).toBe('$a.output.x == true')
  })
})
