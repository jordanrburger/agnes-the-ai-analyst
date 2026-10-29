import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import {
  approvalGroups,
  approvedEntries,
  blankTriggerForm,
  boundariesSummary,
  cancelHeadline,
  dailyValue,
  execFormFrom,
  execRequest,
  focusedTool,
  loadFailure,
  mutationError,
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
    ).toBe('The prompt template does not parse: line 2')
    expect(mutationError(new ApiError('x', 400, [], { code: 'nope' }), 'fallback')).toBe('fallback')
  })
})

describe('triggerRequest', () => {
  it('validates, folds the pending chip and drops the secret for agnes', () => {
    expect(triggerRequest(blankTriggerForm()).error).toBe('Name and prompt template are required.')
    expect(
      triggerRequest({ ...blankTriggerForm(), name: 'a', prompt: 'p', rate: '1.5' }).error,
    ).toMatch(/whole number/)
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
        (entry) => entry.label,
      ),
    ).toEqual(['All tools of GitHub', 'artifact_comment'])
  })
})

describe('execRequest', () => {
  it('resets on a blank form and rejects a bad number', () => {
    expect(execRequest(execFormFrom(null, 'sandbox')).body).toEqual({})
    expect(execRequest({ ...execFormFrom(null, 'sandbox'), maxTurns: '2.5' }).error).toBe(
      'Max turns must be a positive whole number, or empty for the default.',
    )
  })
})

describe('cancelHeadline', () => {
  it('words each outcome', () => {
    expect(cancelHeadline({ state: 'finished' })).toMatch(/^Already finished/)
  })
})

describe('boundaries', () => {
  const now = Date.parse('2026-10-29T12:00:00Z')
  it('drops a figure from an earlier UTC day', () => {
    const limits = { daily_cap_usd: 5, spent_today_usd: 4, as_of: '2026-10-28T23:00:00Z' }
    expect(dailyValue(limits, now)).toBe('$5.00 a day')
    expect(dailyValue({ ...limits, as_of: '2026-10-29T08:00:00Z' }, now)).toBe(
      '$4.00 of $5.00 used today',
    )
    expect(boundariesSummary({ tokenBudgetMonthly: 1000 }, null, now)).toBe('1,000 tokens a month')
  })
})

describe('partialSaveToast', () => {
  it('names what failed', () => {
    const failed = [{ key: 'execution', title: 'Execution' }]
    expect(partialSaveToast(failed, true)).toBe(
      'Saved everything except Execution. The section shows why.',
    )
    expect(partialSaveToast(failed, false)).toBe('Execution wasn’t saved. The section shows why.')
  })
})
