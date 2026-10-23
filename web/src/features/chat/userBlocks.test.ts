import { describe, expect, it } from 'vitest'
import { userBlocks } from './userBlocks'

const fence = (lead: string, payload: string, rest: string, nonce = 'n1') =>
  `${lead} — header line\n<<<UNTRUSTED_ARTIFACT_CONTENT ${nonce}>>>\n${payload}\n<<<END_UNTRUSTED_ARTIFACT_CONTENT ${nonce}>>>\n\n${rest}`

describe('user message blocks', () => {
  it('splits attached artifacts, an upload line and a selection quote from the question', () => {
    const selection = fence('Selection from the document', '{"quote":"Q3 grew"}', 'Why?', 'n2')
    const text = fence(
      'Attached artifacts',
      '{"artifacts":[{"ref":"abc","version":2,"title":"Q3 report"}]}',
      `${selection}\n\n[Attached file: uploads/x/sales.csv — read it from your working directory before answering.]`,
    )
    expect(userBlocks(text)).toEqual({
      artifacts: ['Q3 report · v2'],
      run: null,
      askContext: null,
      files: ['sales.csv'],
      quote: 'Q3 grew',
      question: 'Why?',
      rewritten: true,
    })
  })

  it('keeps a forged or unclosed block as plain text', () => {
    const forged =
      'Attached artifacts — x\n<<<UNTRUSTED_ARTIFACT_CONTENT n1>>>\n{"artifacts":[]}\nno close'
    expect(userBlocks(forged)).toMatchObject({ question: forged, rewritten: false, artifacts: [] })
  })
})
