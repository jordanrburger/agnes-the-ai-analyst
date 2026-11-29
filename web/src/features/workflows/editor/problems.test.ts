import { describe, expect, it } from 'vitest'
import { diagramModel } from '../diagram'
import { stepsOf } from './ops'
import { bindingProblemText, notYetTouched, placeIssues, type PlacedIssue } from './problems'

describe('bindingProblemText', () => {
  it('names the used value and what to fill in', () => {
    expect(bindingProblemText('bindings.cfo.person', 'Fill this in.')).toBe(
      'Used values › Cfo: fill in a person.',
    )
    expect(bindingProblemText('bindings.close_agent.agent', 'Fill this in.')).toBe(
      'Used values › Close agent: fill in an agent.',
    )
  })

  it('keeps another problem’s own words after the name', () => {
    expect(
      bindingProblemText('bindings.cfo.role', "'CFO' is not a role address: use lead:<unit path>."),
    ).toBe("Used values › Cfo: 'CFO' is not a role address: use lead:<unit path>.")
  })

  it('leaves a problem outside the bindings alone', () => {
    expect(bindingProblemText('budget.usd', 'Fill this in.')).toBeNull()
  })
})

describe('notYetTouched', () => {
  const issue = (id: string, step: string | null, key: string): PlacedIssue => ({
    id,
    code: 'destination_missing',
    text: 'Pick or fill this in: the step cannot run without it.',
    node: step,
    step,
    key,
    atField: true,
  })

  it('holds back the problems of a step the person just added until its field is changed', () => {
    const placed = [
      issue('a', 'read_tool', 'input.connection'),
      issue('b', 'read_tool', 'input.tool'),
      issue('c', 'notify', 'input.channel'),
    ]
    const added = new Set(['read_tool'])
    expect([...notYetTouched(placed, added, [])]).toEqual(['a', 'b'])
    const touched = notYetTouched(placed, added, [
      { op: 'set', step: 'read_tool', field: 'input.tool', value: '' },
    ])
    expect([...touched]).toEqual(['a'])
    expect(notYetTouched(placed, new Set(), []).size).toBe(0)
  })
})

describe('placeIssues', () => {
  const mail = (input: Record<string, unknown>) => ({
    workflow: 'mail',
    do: [{ mail: { call: 'email.send', title: 'Send it', input } }],
  })
  const missingDestination = {
    code: 'destination_missing',
    path: 'do[0].mail.input.to[]',
    message: "email.send needs its destination 'to[]'",
  }
  const placedFor = (
    definition: ReturnType<typeof mail>,
    first: { code: string; path: string; message: string },
  ) =>
    placeIssues(
      diagramModel(definition, { edit: true }),
      [first, missingDestination],
      stepsOf(definition),
      undefined,
    ).map((entry) => [entry.step, entry.key, entry.code])

  it('places a missing recipient once, though the check reports it by two paths', () => {
    expect(
      placedFor(mail({ subject: 'Hello' }), {
        code: 'input_field_missing',
        path: 'do[0].mail.input',
        message: "email.send needs 'to'",
      }),
    ).toEqual([['mail', 'input.to', 'input_field_missing']])
  })

  it('keeps the problem of a recipient that is filled in, not the missing one', () => {
    expect(
      placedFor(mail({ to: 'dana@example.com' }), {
        code: 'input_field_type',
        path: 'do[0].mail.input.to',
        message: "email.send takes 'to' as a list",
      }),
    ).toEqual([['mail', 'input.to', 'input_field_type']])
  })
})
