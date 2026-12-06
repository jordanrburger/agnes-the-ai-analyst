import { describe, expect, it } from 'vitest'
import { approvalTitle } from './approvalModel'
import {
  approvalCause,
  foldRuns,
  milestoneText,
  money,
  plainRunError,
  startedBy,
  stepMark,
  stepName,
} from './runs'

describe('money', () => {
  it('shows cents for round amounts and keeps the precision a small amount needs', () => {
    expect(money('0.5')).toBe('$0.50')
    expect(money('0.5000')).toBe('$0.50')
    expect(money('0.026')).toBe('$0.026')
    expect(money('0.0263')).toBe('$0.0263')
    expect(money('0.00004')).toBe('$0.00')
    expect(money('0')).toBe('$0.00')
    expect(money('1')).toBe('$1.00')
    expect(money('13')).toBe('$13.00')
    expect(money('-0.2')).toBe('-$0.20')
    expect(money('NaN')).toBe('$NaN')
    expect(money('0.99995')).toBe('$1.00')
  })
})

describe('a step that waits for a person', () => {
  it('needs you, like an approval, instead of running', () => {
    const wait = { kind: 'question', who: 'person', name: null, you: true } as const
    expect(stepMark({ state: 'running', waits_for: wait }).label).toBe('Needs you')
    expect(stepMark({ state: 'waiting_for_approval' }).label).toBe('Needs you')
    expect(stepMark({ state: 'running' }).label).toBe('Running')
  })
})

describe('step titles', () => {
  const titles = new Map([['publish', 'Post the summary']])

  it('names a step by its title and keeps the round words', () => {
    const step = { step_path: 'publish', branch: '', iteration: 1 }
    expect(stepName(step, titles)).toBe('Post the summary · round 2')
    expect(stepName(step)).toBe('Publish · round 2')
    expect(stepName({ step_path: 'other', branch: '', iteration: 0 }, titles)).toBe('Other')
  })

  it('uses the title in milestones and approval titles', () => {
    const item = { kind: 'approval_decided', state: 'approved', step_path: 'publish', at: '' }
    expect(milestoneText(item as never, titles)).toBe('Approval approved: Post the summary')
    expect(approvalTitle('publish', 'email.send', titles)).toBe('Post the summary · Send an email')
    expect(approvalTitle('publish', 'email.send')).toBe('Publish · Send an email')
  })
})

describe('startedBy', () => {
  const run = { trigger_kind: 'webhook', initiator_name: null, initiator_user_id: null }
  it.each([
    [{ ...run, started_from: 'jira' as const }, 'Jira'],
    [run, 'Webhook'],
  ])('names who started %o', (started, expected) => {
    expect(startedBy(started)).toBe(expected)
  })
})

describe('folding failures', () => {
  const run = (id: string, over: object = {}) => ({
    id,
    mode: 'live',
    state: 'failed',
    failure_reason: 'A step failed.',
    ...over,
  })

  it('folds consecutive live failures with one reason and leaves the rest alone', () => {
    const entries = foldRuns([
      run('a'),
      run('b'),
      run('c', { failure_reason: 'An approval was refused.' }),
      run('d', { mode: 'test' }),
      run('e', { state: 'succeeded' }),
    ])
    expect(entries.map((entry) => entry.kind)).toEqual(['fold', 'run', 'run', 'run'])
    expect(entries[0]).toMatchObject({ kind: 'fold', runs: [{ id: 'a' }, { id: 'b' }] })
  })
})

describe('run causes', () => {
  const approval = {
    outcome: 'denied' as const,
    decided_via: 'person',
    decided_by_name: 'Dana',
    agent_slug: null,
    reason: null,
    decided_at: null,
  }

  it('names the person or the agent who refused', () => {
    expect(approvalCause(approval, 'Send it')).toBe("Dana refused the approval of 'Send it'.")
    expect(
      approvalCause(
        { ...approval, decided_via: 'agent', agent_slug: 'chief', reason: 'looks odd' },
        'Send it',
      ),
    ).toBe("Agent chief refused the approval of 'Send it': looks odd.")
  })

  it('swaps a step id in an error for its title', () => {
    const titles = new Map([['send_it', 'Send it']])
    expect(plainRunError('approval denied for step send_it', titles)).toBe(
      "Approval denied for 'Send it'",
    )
  })
})
