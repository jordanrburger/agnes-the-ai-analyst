import { describe, expect, it } from 'vitest'
import { stepBudgetStatus } from './stepBudget'

const opus = { usd: 2.56, model: 'Claude Opus 5.5' }

describe('step budget status', () => {
  it('says what a set budget is part of and warns when one answer costs more', () => {
    expect(stepBudgetStatus(0.5, { runUsd: 1, defaultUsd: 5, answer: opus })).toEqual({
      placeholder: '0.50',
      beside: "of the workflow's $1.00 a run",
      warning:
        'One answer from Claude Opus 5.5 can cost up to $2.56. The step stops when it reaches this amount.',
    })
  })

  it('shows what applies while the field is empty', () => {
    const bounded = stepBudgetStatus(null, { runUsd: 1, defaultUsd: 5, answer: opus })
    expect(bounded.placeholder).toBe('1.00')
    expect(bounded.beside).toBe("Not set, so the workflow's $1.00 a run applies")
    expect(bounded.warning).toMatch(/^One answer from Claude Opus 5.5/)
    const roomy = stepBudgetStatus(null, { runUsd: 10, defaultUsd: 5, answer: opus })
    expect(roomy).toEqual({
      placeholder: '5.00',
      beside: "Not set, so $5.00 applies, of the workflow's $10.00 a run",
      warning: null,
    })
  })

  it('says so when the workflow has no budget per run', () => {
    expect(stepBudgetStatus(0.5, { runUsd: null, defaultUsd: 5, answer: opus }).beside).toBe(
      'The workflow has no budget per run',
    )
    expect(stepBudgetStatus(null, { runUsd: null, defaultUsd: 5, answer: undefined })).toEqual({
      placeholder: '5.00',
      beside: 'Not set, so $5.00 applies. The workflow has no budget per run',
      warning: null,
    })
  })
})
