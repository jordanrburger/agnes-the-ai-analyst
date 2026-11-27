import { describe, expect, it } from 'vitest'
import { bindingProblemText } from './problems'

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
