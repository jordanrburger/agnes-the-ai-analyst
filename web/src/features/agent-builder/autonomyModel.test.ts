import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import {
  MESSAGES,
  approvalGroups,
  approvedEntries,
  blankTriggerForm,
  boundariesSummary,
  boundaryRows,
  dailyValue,
  execFormFrom,
  execRequest,
  focusedTool,
  loadFailure,
  mutationError,
  parseAgentFacts,
  partialSaveToast,
  triggerRequest,
  type ApprovalItem,
} from './autonomyModel'

const tool = (key: string, label: string, source: string, kind = 'agnes'): ApprovalItem => ({
  key,
  label,
  source,
  kind,
  mutating: false,
})

describe('autonomy errors', () => {
  it('classifies load failures and maps mutation codes', () => {
    expect(loadFailure(new ApiError('x', 501))).toBe('pg')
    expect(loadFailure(new ApiError('x', 403, [], { kind: 'agent_profiles_disabled' }))).toBe(
      'disabled',
    )
    expect(
      mutationError(
        new ApiError('x', 422, [], { code: 'invalid_prompt_template', message: 'line 2' }),
        'fallback',
      ),
    ).toBe(`${MESSAGES.invalid_prompt_template}: line 2`)
    expect(mutationError(new ApiError('x', 400, [], { code: 'nope' }), 'fallback')).toBe('fallback')
  })
})

describe('triggerRequest', () => {
  it('validates, folds the pending chip and drops the secret for agnes', () => {
    expect(triggerRequest(blankTriggerForm()).error).toBeTruthy()
    expect(
      triggerRequest({ ...blankTriggerForm(), name: 'a', prompt: 'p', rate: '1.5' }).error,
    ).toBe(MESSAGES.invalid_rate_limit)
    const { body } = triggerRequest({
      ...blankTriggerForm(),
      name: ' pr ',
      prompt: 'p',
      events: ['Comment'],
      eventsDraft: 'Issue, Comment',
      when: 'a eq 1\n\n',
      secret: 'ignored',
    })
    expect(body).toMatchObject({
      name: 'pr',
      event_filter: ['Comment', 'Issue'],
      payload_filter: ['a eq 1'],
      rate_limit_per_hour: 60,
    })
    expect(body).not.toHaveProperty('secret')
  })
})

describe('approvals', () => {
  const available = [
    tool('agnes:artifact_comment', 'artifact_comment', 'Agnes'),
    tool('tool:t1', 'create_issue', 'GitHub', 'passthrough'),
  ]
  it('finds a deep-linked tool by its server-prefixed name', () => {
    expect(focusedTool('mcp__agnes__artifact_comment', available)?.key).toBe(
      'agnes:artifact_comment',
    )
    expect(focusedTool('missing', available)).toBeUndefined()
  })
  it('resolves approved keys, including a whole source, and leaves stale ones out', () => {
    const groups = approvalGroups(available, { t1: 'gh' })
    expect(
      approvedEntries(['source:gh', 'agnes:artifact_comment', 'agnes:gone'], groups).map(
        (entry) => entry.key,
      ),
    ).toEqual(['source:gh', 'agnes:artifact_comment'])
  })
})

describe('execRequest', () => {
  it('resets on a blank form, rejects a bad number and keeps fields the form does not edit', () => {
    expect(execRequest(execFormFrom(null, 'sandbox')).body).toEqual({})
    expect(execRequest({ ...execFormFrom(null, 'sandbox'), maxTurns: '2.5' }).error).toBeTruthy()
    expect(
      execRequest(execFormFrom({ max_run_minutes: 10, max_turns: 4 }, 'sandbox')).body,
    ).toMatchObject({ max_turns: 4, max_run_minutes: 10 })
  })
})

describe('boundaries', () => {
  const now = Date.parse('2026-10-29T12:00:00Z')
  it('drops a figure from an earlier UTC day', () => {
    const limits = { daily_cap_usd: 5, spent_today_usd: 4, as_of: '2026-10-28T23:00:00Z' }
    expect(dailyValue(limits, now)).not.toContain('$4.00')
    expect(dailyValue({ ...limits, as_of: '2026-10-29T08:00:00Z' }, now)).toContain('$4.00')
    expect(boundariesSummary({ tokenBudgetMonthly: 1000 }, null, now)).toContain('1,000')
  })
})

describe('monthly token cap', () => {
  it('keeps a stored 0 as a cap and treats only a missing value as no cap', () => {
    expect(parseAgentFacts({ token_budget_monthly: null }).tokenBudgetMonthly).toBeNull()
    expect(parseAgentFacts({}).tokenBudgetMonthly).toBeNull()
    expect(parseAgentFacts({ token_budget_monthly: 0 }).tokenBudgetMonthly).toBe(0)
    expect(parseAgentFacts({ token_budget_monthly: 1000 }).tokenBudgetMonthly).toBe(1000)
  })

  it('says a cap of 0 blocks runs and keeps the wording for the others', () => {
    const now = Date.parse('2026-10-29T12:00:00Z')
    const monthly = (value: number | null) =>
      boundaryRows({ model: '', tokenBudgetMonthly: value }, null, now).find(
        (row) => row.label === 'Monthly tokens',
      )?.value
    expect(monthly(null)).toBe('No cap')
    expect(monthly(0)).toBe('0 (runs are blocked)')
    expect(monthly(1000)).toBe('1,000')
    expect(boundariesSummary({ tokenBudgetMonthly: null }, null, now)).toBe('No monthly cap')
    expect(boundariesSummary({ tokenBudgetMonthly: 0 }, null, now)).toBe(
      '0 tokens a month — runs are blocked',
    )
    expect(boundariesSummary({ tokenBudgetMonthly: 1000 }, null, now)).toBe('1,000 tokens a month')
  })
})

describe('partialSaveToast', () => {
  it('names what failed and tells a partial save from a lone failure', () => {
    const failed = [{ key: 'execution', title: 'Execution' }]
    expect(partialSaveToast(failed, true)).toContain('Execution')
    expect(partialSaveToast(failed, true)).not.toBe(partialSaveToast(failed, false))
  })
})
