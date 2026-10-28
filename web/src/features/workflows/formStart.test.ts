import { describe, expect, it } from 'vitest'
import { formAnswers, formFields, formValues } from './formStart'

const SCHEMA = {
  type: 'object',
  properties: {
    title: { type: 'string', maxLength: 4000, minLength: 1 },
    level: { type: 'string', enum: ['low', 'high'] },
    count: { type: 'integer' },
    urgent: { type: 'boolean' },
  },
  required: ['title'],
  additionalProperties: false,
}

describe('formStart', () => {
  it('turns the compiled schema into form fields with sensible starting values', () => {
    const fields = formFields(SCHEMA)
    expect(fields.map((f) => [f.name, f.kind])).toEqual([
      ['title', 'multiline'],
      ['level', 'select'],
      ['count', 'number'],
      ['urgent', 'toggle'],
    ])
    expect(formValues(SCHEMA)).toEqual({ title: '', level: '', count: null, urgent: false })
  })

  it('sends only what was answered and refuses what the form would refuse', () => {
    expect(formAnswers(SCHEMA, { title: 'Laptop', level: '', count: 2, urgent: true })).toEqual({
      title: 'Laptop',
      count: 2,
      urgent: true,
    })
    expect(() =>
      formAnswers(SCHEMA, { title: ' ', level: '', count: null, urgent: false }),
    ).toThrow('needs an answer')
    expect(() => formAnswers(SCHEMA, { title: 'x', level: '', count: 1.5, urgent: false })).toThrow(
      'whole number',
    )
  })
})
