import { describe, expect, it } from 'vitest'
import { describeApproval, describeReferences, loopScope } from './plain'

const who = (value: unknown) => describeApproval(value)?.who

describe('describeApproval', () => {
  it('names the binding instead of the expression', () => {
    expect(who('person($bindings.owner)')).toBe('Owner')
    expect(who('agent($bindings.reviewer)')).toBe('Reviewer agent')
    expect(who('agent($bindings.content_agent)')).toBe('Content agent')
  })

  it('joins an either-or approval and a two-stage approval', () => {
    expect(who('agent($bindings.reviewer) or person($bindings.owner)')).toBe(
      'Reviewer agent (or Owner if it hands it on)',
    )
    expect(describeApproval('agent($bindings.reviewer) or person($bindings.owner)')?.title).toBe(
      'Reviewer agent approves, or hands it to Owner',
    )
    const both = describeApproval(['agent($bindings.reviewer)', 'person($bindings.owner)'])
    expect(both).toMatchObject({
      who: 'Reviewer agent and Owner',
      title: 'Reviewer agent and Owner approve',
    })
  })

  it('keeps the raw policy for the tooltip and says nothing for none', () => {
    expect(describeApproval('person($bindings.owner)')).toMatchObject({
      title: 'Owner approves',
      exact: 'person($bindings.owner)',
    })
    expect(describeApproval('none')).toBeNull()
    expect(describeApproval(undefined)).toBeNull()
    expect(who('person')).toBe('Person')
  })
})

describe('describeReferences with titles', () => {
  it('names a step by its title', () => {
    const titles = new Map([['draft', 'First draft']])
    expect(describeReferences('Use $draft.output.final_text.', new Set(), titles)).toBe(
      'Use final text from First draft.',
    )
    expect(describeReferences('Use $draft.', new Set(), titles)).toBe(
      'Use the result of First draft.',
    )
    expect(describeReferences('Use $draft.')).toBe('Use the result of Draft.')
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
      'input topic, the last successful run, the result of Scan',
    )
  })

  it('names run and rework fields distinctly and loop variables as the current one', () => {
    expect(describeReferences('$run.id $run.started_at $run.trigger_kind $run.zzz')).toBe(
      'the run id when the run started what started the run zzz of the run',
    )
    expect(describeReferences('$rework.max_repeats $rework.round $rework.zzz')).toBe(
      'the repeat limit the round number zzz of the rework',
    )
    expect(describeReferences('$item.title and $row', new Set(['item']))).toBe(
      'title of the current item and the result of Row',
    )
    expect(describeReferences('$item.title')).toBe('title from Item')
    const scoped = loopScope(new Set(), { as: 'draft' })
    expect(describeReferences('$draft.title', scoped)).toBe('title of the current draft')
    expect(describeReferences('$draft.title')).toBe('title from Draft')
    expect(loopScope(new Set(), {}).has('item')).toBe(true)
  })

  it('leaves text without references alone', () => {
    expect(describeReferences('Costs $5 today')).toBe('Costs $5 today')
  })
})
