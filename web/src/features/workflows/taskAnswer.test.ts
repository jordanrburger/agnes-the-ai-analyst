import { describe, expect, it } from 'vitest'
import {
  answerRows,
  decisionAnswer,
  choiceLabels,
  decisionOf,
  personAnswer,
  taskFields,
  taskPartsOf,
  withLineBreaks,
} from './taskAnswer'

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
      choices: [],
      note: 'note',
      noteRequired: false,
      noteLabel: 'Note',
    })
  })

  it('keeps Approve and Reject when the note is required, and says the note is needed', () => {
    const noted = taskFields({
      type: 'object',
      properties: { note: { type: 'string' }, approved: { type: 'boolean' } },
      required: ['note', 'approved'],
    })
    expect(decisionOf(noted)).toEqual({
      field: 'approved',
      kind: 'boolean',
      choices: [],
      note: 'note',
      noteRequired: true,
      noteLabel: 'Note',
    })
  })

  it('keeps the plain fields when the note is required but the yes-or-no field is not', () => {
    const noteOnly = taskFields({
      type: 'object',
      properties: { approved: { type: 'boolean' }, note: { type: 'string' } },
      required: ['note'],
    })
    expect(decisionOf(noteOnly)).toBeUndefined()
  })

  it('sends a required note as written and an optional one trimmed', () => {
    const required = taskFields({
      type: 'object',
      properties: { approved: { type: 'boolean' }, note: { type: 'string' } },
      required: ['approved', 'note'],
    })
    expect(decisionAnswer(decisionOf(required)!, true, '  At the listed price ')).toEqual({
      approved: true,
      note: '  At the listed price ',
    })
    expect(decisionAnswer(decisionOf(flagged)!, false, '  Too dear ')).toEqual({
      approved: false,
      note: 'Too dear',
    })
  })

  it('is one required pick of a few options with an optional note', () => {
    const pick = taskFields({
      type: 'object',
      properties: { decision: { enum: ['pass on', 'stop'] }, note: { type: 'string' } },
      required: ['decision'],
    })
    expect(decisionOf(pick)).toEqual({
      field: 'decision',
      kind: 'choice',
      choices: ['pass on', 'stop'],
      note: 'note',
      noteRequired: false,
      noteLabel: 'Note',
    })
    const optional = taskFields({
      type: 'object',
      properties: { decision: { enum: ['pass on', 'stop'] } },
    })
    expect(decisionOf(optional)).toBeUndefined()
  })

  it('is a step without an answer shape whose name says approve or OK', () => {
    const decision = decisionOf(free, 'ok_intake')
    expect(decision).toMatchObject({
      field: 'answer',
      kind: 'named',
      choices: [],
      note: undefined,
      noteRequired: false,
    })
    expect(decisionOf(free, 'approveReply')?.kind).toBe('named')
    expect(decisionOf(free, 'book_flight')).toBeUndefined()
    expect(decisionAnswer(decision!, true, '')).toEqual({ answer: 'Approved' })
    expect(decisionAnswer(decision!, false, 'Wrong car')).toEqual({ answer: 'Rejected: Wrong car' })
    const schema = { type: 'object', properties: { answer: { type: 'string' } } }
    expect(
      personAnswer(
        { answer: 'Rejected: Wrong car' },
        { step_path: 'approveReply', answer_schema: schema },
      ),
    ).toEqual({ verdict: 'Rejected', note: 'Wrong car' })
  })

  it('answers in the shape its schema asks for', () => {
    const flag = {
      field: 'approved',
      kind: 'boolean',
      choices: [],
      note: 'note',
      noteRequired: false,
    } as const
    expect(decisionAnswer(flag, false, 'Wrong price')).toEqual({
      approved: false,
      note: 'Wrong price',
    })
    expect(decisionAnswer(flag, true, '')).toEqual({ approved: true })
  })
})

describe('the question a person reads', () => {
  it('keeps the line breaks of the task, not of lists or tables', () => {
    expect(withLineBreaks('Check it.\nCustomer: Acme\nCar: VW')).toBe(
      'Check it.\\\nCustomer: Acme\\\nCar: VW',
    )
    expect(withLineBreaks('- one\n- two')).toBe('- one\n- two')
    expect(withLineBreaks('Run:\n```\na\nb\n```')).toBe('Run:\n```\na\nb\n```')
    expect(withLineBreaks('First.\n\nSecond.')).toBe('First.\n\nSecond.')
    expect(withLineBreaks('A\r\nB')).toBe('A\\\nB')
    expect(withLineBreaks('Text\n    code()')).toBe('Text\n    code()')
    expect(withLineBreaks('[Invoice](\nhttps://x.example/1\n)')).toBe(
      '[Invoice](\nhttps://x.example/1\n)',
    )
    expect(withLineBreaks('Price (net\nfor C-1042')).toBe('Price (net\\\nfor C-1042')
  })

  it('keeps choices that read the same apart', () => {
    expect(choiceLabels(['pass_on', 'stop'])).toEqual(['Pass on', 'Stop'])
    expect(choiceLabels(['-1', '1'])).toEqual(['-1', '1'])
  })

  it('takes only well-formed parts', () => {
    expect(taskPartsOf([{ text: 'Check it.' }, { label: 'Car', value: 'VW' }])).toEqual([
      { text: 'Check it.' },
      { label: 'Car', value: 'VW' },
    ])
    expect(taskPartsOf(null)).toBeNull()
    expect(taskPartsOf([{ label: 'Car' }])).toBeNull()
  })
})

describe('an answer shown on the run page', () => {
  it('reads as label and value, not JSON', () => {
    expect(answerRows({ answer: 'Ship it' })).toEqual([
      { label: 'Answer', value: 'Ship it', kind: 'text' },
    ])
    expect(answerRows({ approved: true, part_number: 'BX-12', price: 1200, note: null })).toEqual([
      { label: 'Approved', value: 'Yes', kind: 'text' },
      { label: 'Part number', value: 'BX-12', kind: 'text' },
      { label: 'Price', value: '1,200', kind: 'text' },
      { label: 'Note', value: '—', kind: 'text' },
    ])
  })

  it('leaves nested or empty output to the code view', () => {
    expect(answerRows({ rows: [1, 2] })).toBeNull()
    expect(answerRows({})).toBeNull()
    expect(answerRows('text')).toBeNull()
  })

  it("reads an agent step's free text fields as Markdown and its lists as JSON", () => {
    expect(
      answerRows(
        { page: '# Brief\n\n- one', verdict: 'ok', stock: [{ qty: 2 }] },
        new Set(['page']),
      ),
    ).toEqual([
      { label: 'Page', value: '# Brief\n\n- one', kind: 'markdown' },
      { label: 'Verdict', value: 'ok', kind: 'text' },
      { label: 'Stock', value: '[\n  {\n    "qty": 2\n  }\n]', kind: 'json' },
    ])
  })
})
