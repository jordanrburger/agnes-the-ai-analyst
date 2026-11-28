import { describe, expect, it } from 'vitest'
import type { ApiClient } from '../../../api/client'
import { agentAnswerCosts, stepBudgetStatus } from './stepBudget'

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

describe('agent answer costs', () => {
  it('finds an own agent by its id as well as its slug, a shared one by the value the picker writes', async () => {
    const rows = [
      {
        id: 'a-1',
        slug: 'finance',
        mine: true,
        answer_max_usd: 2.56,
        answer_model: 'Claude Opus 5.5',
      },
      { id: 'b-2', slug: 'lent', mine: false, answer_max_usd: 1, answer_model: null },
      {
        id: 'c-3',
        slug: 'c-3',
        owner_slug: 'borrowed',
        mine: false,
        answer_max_usd: 0.5,
        answer_model: null,
      },
    ]
    const api = {
      GET: async () => ({ data: { data: rows }, response: new Response(null, { status: 200 }) }),
    } as unknown as ApiClient
    const costs = await agentAnswerCosts(api)
    expect(costs.get('a-1')).toEqual(opus)
    expect(costs.get('finance')).toEqual(opus)
    expect(costs.get('lent')?.usd).toBe(1)
    expect(costs.has('b-2')).toBe(false)
    expect(costs.get('c-3')?.usd).toBe(0.5)
    expect(costs.has('borrowed')).toBe(false)
  })
})
