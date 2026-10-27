import { describe, expect, it } from 'vitest'
import { canResume, consentRequestsFor, countSteps, summarizeSteps, workflowState } from './present'
import { DEFINITION_V2 } from './testing/fixtures'

describe('summarizeSteps', () => {
  const steps = summarizeSteps(DEFINITION_V2)

  it('lists steps in order with a sentence each, nested ones under their parent', () => {
    expect(steps.map((s) => s.path)).toEqual(['Read', 'Decide', 'Decide › Ask', 'Notify'])
    expect(steps[0]!.text).toBe(
      'Agent support-reviewer works on: Read the new comments and mark the real problems',
    )
    expect(steps[3]!.text).toBe('Calls slack.post_message, approved by person')
  })

  it('counts by kind', () => {
    expect(countSteps(steps)).toEqual({ steps: 4, agents: 1, actions: 1, people: 1 })
  })
})

describe('consentRequestsFor', () => {
  it('finds what the definition asks of this viewer, through a binding', () => {
    expect(consentRequestsFor(DEFINITION_V2, { email: 'Lender@Example.com' })).toEqual([
      { connection: 'Slack', operations: ['slack.post_message'], expires: null },
    ])
    expect(consentRequestsFor(DEFINITION_V2, { email: 'someone@example.com' })).toEqual([])
    expect(consentRequestsFor(DEFINITION_V2, { email: null })).toEqual([])
  })
})

describe('canResume', () => {
  const paused = workflowState({ paused_reason: 'x' })
  it('lets a deputy resume only what the owner or a failure limit paused', () => {
    expect(canResume(paused, 'consent_revoked', 'owner')).toBe(true)
    expect(canResume(paused, 'consent_revoked', 'deputy')).toBe(false)
    expect(canResume(paused, 'failure_threshold', 'deputy')).toBe(true)
    expect(canResume(paused, 'owner_request', 'none')).toBe(false)
    expect(canResume(workflowState({ active_version: 1 }), null, 'owner')).toBe(false)
  })
})
