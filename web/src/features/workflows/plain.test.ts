import { describe, expect, it } from 'vitest'
import { describeApproval, describeReferences } from './plain'

const who = (value: unknown) => describeApproval(value)?.who

describe('describeApproval', () => {
  it('names the binding instead of the expression', () => {
    expect(who('person($bindings.owner)')).toBe('Owner')
    expect(who('agent($bindings.reviewer)')).toBe('Reviewer agent')
    expect(who('agent($bindings.content_agent)')).toBe('Content agent')
  })

  it('joins an either-or approval and a two-stage approval', () => {
    expect(who('agent($bindings.reviewer) or person($bindings.owner)')).toBe(
      'Reviewer agent, or Owner',
    )
    const both = describeApproval(['agent($bindings.reviewer)', 'person($bindings.owner)'])
    expect(both).toMatchObject({ who: 'Reviewer agent and Owner', verb: 'approve' })
  })

  it('keeps the raw policy for the tooltip and says nothing for none', () => {
    expect(describeApproval('person($bindings.owner)')).toMatchObject({
      verb: 'approves',
      exact: 'person($bindings.owner)',
    })
    expect(describeApproval('none')).toBeNull()
    expect(describeApproval(undefined)).toBeNull()
    expect(who('person')).toBe('Person')
  })
})

describe('describeReferences', () => {
  it('turns references into plain words', () => {
    expect(describeReferences('Tell $bindings.channel about $draft.output.final_text.')).toBe(
      'Tell the channel about final text from Draft.',
    )
    expect(describeReferences('Feedback: $rework.feedback.reason')).toBe(
      "Feedback: the reviewer's feedback",
    )
    expect(describeReferences('$rework.feedback.payload and $rework.iteration')).toBe(
      'the rejected draft and the round number',
    )
    expect(describeReferences('$run.input.topic, $run.previous_success, $scan.output')).toBe(
      'topic from the input, the previous successful run, the result of Scan',
    )
  })

  it('leaves text without references alone', () => {
    expect(describeReferences('Costs $5 today')).toBe('Costs $5 today')
  })
})
