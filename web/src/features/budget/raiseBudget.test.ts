import { describe, expect, it } from 'vitest'
import {
  agentScopeNotes,
  amountProblem,
  budgetStopOf,
  limitsOf,
  parseAmount,
  spentLine,
  stepScopeOps,
  stepSaveLabel,
} from './raiseBudget'

const decision = {
  error_code: 'step_budget_reached',
  budget: {
    limit_usd: 0.5,
    stopped_by: 'step',
    step_usd: 0.5,
    step_default_usd: 5,
    agent_usd: null,
    ceiling_usd: 50,
    agent_id: 'a1',
    answer_max_usd: 2.56,
    spent_usd: 0.51,
  },
}

describe('raise the budget', () => {
  it('reads a budget stop and says how much it spent of what it had', () => {
    const stop = budgetStopOf(decision)
    expect(stop?.stoppedBy).toBe('step')
    expect(spentLine(stop!)).toBe('Spent $0.51 of $0.50')
    expect(budgetStopOf({ error_code: 'other' })).toBeNull()
  })

  it('marks the limit that stopped the run', () => {
    const rows = limitsOf({
      stop: budgetStopOf(decision),
      stepUsd: 0.5,
      agentUsd: null,
      workflowUsd: 1,
      ceilingUsd: 50,
      withStep: true,
    })
    expect(rows.filter((row) => row.stopped).map((row) => row.key)).toEqual(['step'])
    expect(rows.map((row) => row.key)).toEqual(['step', 'agent', 'workflow', 'ceiling'])
  })

  it('refuses an amount above the admin ceiling', () => {
    expect(amountProblem(parseAmount('$60'), 50)).toMatch(/Ask an admin/)
    expect(amountProblem(parseAmount('2'), 50)).toBeUndefined()
  })

  it('warns when a raised agent budget would push a step without its own past the workflow', () => {
    const base = { stepUsd: null, stepDefaultUsd: 5, workflowUsd: 1 }
    expect(agentScopeNotes({ ...base, amount: 2 })[0]).toMatch(/could not start/)
    expect(agentScopeNotes({ ...base, amount: 0.8 })).toEqual([])
    expect(agentScopeNotes({ ...base, stepUsd: 0.5, amount: 2 })).toEqual([])
  })

  it('raises the workflow budget too when the step would exceed it', () => {
    expect(stepScopeOps('research', 2, 1)).toEqual([
      { op: 'set', step: 'research', field: 'budget.usd', value: 2 },
      { op: 'set', step: null, field: 'budget.usd', value: 2 },
    ])
    expect(stepScopeOps('research', 1, 5)).toHaveLength(1)
    expect(stepSaveLabel(4, true)).toBe('Save version 4 and activate')
  })
})
