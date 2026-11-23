import { describe, expect, it } from 'vitest'
import { approvalTitle } from './approvalModel'
import { milestoneText, money, startedBy, stepName } from './runs'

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
