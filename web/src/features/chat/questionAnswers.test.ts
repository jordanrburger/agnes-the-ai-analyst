import { describe, expect, it } from 'vitest'
import { answersFrom } from './questionAnswers'

describe('question answers', () => {
  it('maps the 1-based steps of the design-system block to answers keyed by question', () => {
    const specs = [
      {
        question: 'Who?',
        multiSelect: false,
        options: [{ label: 'Finance' }, { label: 'Everyone' }],
      },
      { question: 'Which?', multiSelect: true, options: [{ label: 'A' }, { label: 'B' }] },
    ]
    expect(
      answersFrom(specs, { selections: { 1: ['0'], 2: ['0', '1'] }, customAnswers: { 2: ' C ' } }),
    ).toEqual({ 'Who?': 'Finance', 'Which?': 'A, B, C' })
    expect(answersFrom(specs, { selections: {}, customAnswers: {} })).toEqual({})
  })
})
