import { describe, expect, it } from 'vitest'
import {
  buildFlow,
  canResume,
  consentRequestsFor,
  countSteps,
  summarizeSteps,
  workflowState,
} from './present'
import { DEFINITION_V2 } from './testing/fixtures'

describe('buildFlow', () => {
  const flow = buildFlow(DEFINITION_V2)

  it('puts each step in the lane of what does the work', () => {
    expect(flow).toContain('flowchart LR')
    expect(flow).toMatch(/subgraph agents\["Agents"\][\s\S]*Read/)
    expect(flow).toMatch(/subgraph actions\["Actions"\][\s\S]*Notify/)
    expect(flow).toMatch(/subgraph people\["People"\][\s\S]*Ask/)
    expect(flow).toMatch(/subgraph checks\["Checks"\][\s\S]*Decide\?/)
  })

  it('labels the branches of a decision and lets the unmatched case fall through', () => {
    expect(flow).toMatch(/-- "'?read\.output\.problem == true'?" -->/i)
    expect(flow.split('\n').filter((l) => l.includes('-->')).length).toBeGreaterThanOrEqual(4)
  })

  it('never lets a definition text break out of a label', () => {
    const hostile = buildFlow({
      do: [{ 'x"]; click n0 call alert(1)': { agent: 'a', task: '"> <script>' } }],
    })
    expect(hostile).not.toContain('<script>')
    expect(hostile.split('\n').every((l) => (l.match(/"/g) ?? []).length % 2 === 0)).toBe(true)
  })

  it('draws a fork as branches that join and a loop as a dashed way back', () => {
    const drawn = buildFlow({
      do: [
        { fan: { fork: { left: { agent: 'a' }, right: { call: 'slack.post_message' } } } },
        { again: { for: { max_iterations: 3, do: [{ work: { agent: 'b' } }] } } },
        { last: { call: 'linear.create_comment' } },
      ],
    })
    expect(drawn).toContain('at the same time')
    expect(drawn).toContain('repeat up to 3 times')
    expect(drawn).toMatch(/-\.->/)
  })
})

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

