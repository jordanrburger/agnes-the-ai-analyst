import { describe, expect, it } from 'vitest'
import {
  buildFlow,
  flowGraph,
  canResume,
  consentRequestsFor,
  countSteps,
  summarizeSteps,
  workflowState,
} from './present'
import { DEFINITION_V2 } from './testing/fixtures'

function graphOf(definition: Parameters<typeof flowGraph>[0]) {
  const { nodes, edges } = flowGraph(definition)
  const byLabel = (label: string) => nodes.find((n) => n.label === label)!
  const next = (from: string) => edges.filter((e) => e.from === from).map((e) => e.to)
  const reaches = (from: string, to: string, seen = new Set<string>()): boolean => {
    if (from === to) return true
    if (seen.has(from)) return false
    seen.add(from)
    return next(from).some((n) => reaches(n, to, seen))
  }
  return { nodes, edges, byLabel, next, reaches }
}

describe('flowGraph', () => {
  it('puts each step in the lane of what does the work', () => {
    const g = graphOf(DEFINITION_V2)
    expect(g.byLabel('Read').lane).toBe('agents')
    expect(g.byLabel('Notify').lane).toBe('actions')
    expect(g.byLabel('Ask').lane).toBe('people')
    expect(g.byLabel('Decide?').lane).toBe('checks')
  })

  it('ends the workflow where a switch defaults to end, and where there is no default', () => {
    const withEnd = graphOf(DEFINITION_V2)
    const decide = withEnd.byLabel('Decide?').id
    expect(withEnd.reaches(withEnd.byLabel('Ask').id, withEnd.byLabel('Notify').id)).toBe(true)
    const end = withEnd.byLabel('End')
    expect(withEnd.next(decide)).toContain(end.id)
    expect(withEnd.next(end.id)).toEqual([])

    const noDefault = graphOf({
      do: [
        { pick: { switch: [{ when: 'a == 1', do: [{ one: { agent: 'a' } }] }] } },
        { after: { call: 'slack.post_message' } },
      ],
    })
    const pick = noDefault.byLabel('Pick?').id
    expect(noDefault.next(pick)).toContain(noDefault.byLabel('End').id)
    expect(noDefault.next(pick)).not.toContain(noDefault.byLabel('After').id)
    expect(noDefault.reaches(noDefault.byLabel('One').id, noDefault.byLabel('After').id)).toBe(true)
  })

  it('never lets a definition text break out of a label', () => {
    const hostile = buildFlow({
      do: [{ 'x"]; click n0 call alert(1)': { agent: 'a', task: '"> <script>' } }],
    })
    expect(hostile).not.toContain('<script>')
    expect(hostile.split('\n').every((l) => (l.match(/"/g) ?? []).length % 2 === 0)).toBe(true)
  })

  it('joins the branches of a fork and sends a loop back to its start', () => {
    const g = graphOf({
      do: [
        { fan: { fork: { left: { agent: 'a' }, right: { call: 'slack.post_message' } } } },
        { again: { for: { max_iterations: 3, do: [{ work: { agent: 'b' } }] } } },
        { last: { call: 'linear.create_comment' } },
      ],
    })
    const head = g.nodes.find((n) => n.label.startsWith('Again'))!
    expect(g.next(g.byLabel('Left').id)).toContain(head.id)
    expect(g.next(g.byLabel('Right').id)).toContain(head.id)
    expect(g.edges.some((e) => e.dashed && e.to === head.id)).toBe(true)
    expect(g.reaches(head.id, g.byLabel('Last').id)).toBe(true)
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
