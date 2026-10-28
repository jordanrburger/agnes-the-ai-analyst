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
    expect(steps[3]!.text).toBe('Calls slack.post_message, approved by Person')
  })

  it('counts by kind', () => {
    expect(countSteps(steps)).toEqual({ steps: 4, agents: 1, actions: 1, people: 1 })
  })
})

describe('step explanations', () => {
  const definition = {
    bindings: { reviewer: { person: 'petr@keboola.com' }, notes: { collection: 'team-notes' } },
    do: [
      {
        ask: {
          human: '$bindings.reviewer',
          task: 'pick yes or no',
          output_schema: { 'note?': 'string', verdict: ['yes', 'no'] },
        },
      },
      { both: { call: 'agnes.query', input: { sql: 'select 1 from t' }, approval: 'none' } },
      {
        background: {
          call: 'agnes.search_collection',
          input: { query: 'project', top_k: 3, collection: '$bindings.notes' },
          approval: 'none',
        },
      },
      {
        route: {
          switch: [
            { when: '$ask.output.verdict == "yes"', do: [{ both: { call: 'agnes.query' } }] },
            { default: 'end' },
          ],
        },
      },
    ],
  }
  const steps = summarizeSteps(definition as never)
  const find = (path: string) => steps.find((s) => s.path === path)!

  it('says what a person step asks, who answers, where and what the answer holds', () => {
    const ask = find('Ask')
    expect(ask.details.map((d) => d.label)).toEqual(['Asks', 'Who answers', 'Where', 'Answer'])
    expect(ask.details[0]!.text).toBe('pick yes or no')
    expect(ask.details[1]!.text).toContain('petr@keboola.com')
    expect(ask.details[2]!.text).toContain('Needs you')
    expect(ask.details[3]!.text).toBe('verdict: yes or no; note (optional)')
  })

  it('shows the SQL of a data query and the search of a collection search', () => {
    const query = find('Both')
    expect(query.text).toContain('read-only')
    expect(query.details).toEqual([{ label: 'Query', text: 'select 1 from t', code: true }])
    const search = find('Background')
    expect(search.text).toContain('team-notes')
    expect(search.text).toContain('project')
    expect(search.text).toContain('top 3')
  })

  it('lists the cases of a switch with their conditions and where they go', () => {
    const cases = find('Route').details[0]!
    expect(cases.lines).toEqual([
      'If Ask: verdict is yes → Both',
      'Otherwise → the run ends',
    ])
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
