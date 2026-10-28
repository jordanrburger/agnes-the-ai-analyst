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
      ['urgent', 'select'],
    ])
    expect(formValues(SCHEMA)).toEqual({ title: '', level: '', count: null, urgent: '' })
  })

  it('sends only what was answered and refuses what the form would refuse', () => {
    expect(formAnswers(SCHEMA, { title: 'Laptop', level: '', count: 2, urgent: 'yes' })).toEqual({
      title: 'Laptop',
      count: 2,
      urgent: true,
    })
    expect(formAnswers(SCHEMA, { title: 'Laptop', level: '', count: null, urgent: 'no' })).toEqual({
      title: 'Laptop',
      urgent: false,
    })
    expect(formAnswers(SCHEMA, { title: 'Laptop', level: '', count: null, urgent: '' })).toEqual({
      title: 'Laptop',
    })
    expect(() => formAnswers(SCHEMA, { title: ' ', level: '', count: null, urgent: '' })).toThrow(
      'needs an answer',
    )
    expect(() => formAnswers(SCHEMA, { title: 'x', level: '', count: 1.5, urgent: '' })).toThrow(
      'whole number',
    )
  })

  it('keeps a chosen option even when it reads as blank text', () => {
    const schema = {
      type: 'object',
      properties: { mark: { type: 'string', enum: ['\uFEFF', 'normal'] } },
      required: ['mark'],
    }
    expect(formAnswers(schema, { mark: '\uFEFF' })).toEqual({ mark: '\uFEFF' })
  })
})
