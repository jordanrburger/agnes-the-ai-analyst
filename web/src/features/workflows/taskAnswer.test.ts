import { describe, expect, it } from 'vitest'
import { answerRows, decisionAnswer, decisionOf, taskFields } from './taskAnswer'

const free = taskFields({
  type: 'object',
  properties: { answer: { type: 'string' } },
  required: ['answer'],
})

const flagged = taskFields({
  type: 'object',
  properties: { approved: { type: 'boolean' }, note: { type: 'string' } },
  required: ['approved'],
})

describe('a person step that asks for a decision', () => {
  it('is never a free-text step, whatever the step is called', () => {
    expect(decisionOf(free)).toBeUndefined()
  })

  it('is one yes-or-no field with an optional note, whatever the step is called', () => {
    expect(decisionOf(flagged)).toEqual({
      field: 'approved',
      kind: 'boolean',
      note: 'note',
    })
  })

  it('answers in the shape its schema asks for', () => {
    const flag = { field: 'approved', kind: 'boolean', note: 'note' } as const
    expect(decisionAnswer(flag, false, 'Wrong price')).toEqual({
      approved: false,
      note: 'Wrong price',
    })
    expect(decisionAnswer(flag, true, '')).toEqual({ approved: true })
  })
})

describe('an answer shown on the run page', () => {
  it('reads as label and value, not JSON', () => {
    expect(answerRows({ answer: 'Ship it' })).toEqual([{ label: 'Answer', value: 'Ship it' }])
    expect(answerRows({ approved: true, part_number: 'BX-12', price: 1200, note: null })).toEqual([
      { label: 'Approved', value: 'Yes' },
      { label: 'Part number', value: 'BX-12' },
      { label: 'Price', value: '1,200' },
      { label: 'Note', value: '—' },
    ])
  })

  it('leaves nested or empty output to the code view', () => {
    expect(answerRows({ rows: [1, 2] })).toBeNull()
    expect(answerRows({})).toBeNull()
    expect(answerRows('text')).toBeNull()
  })
})
