import { describe, expect, it } from 'vitest'
import { userBlocks, withoutWorkingCopy } from './userBlocks'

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
      about: null,
      askContext: null,
      view: null,
      files: ['sales.csv'],
      quote: 'Q3 grew',
      replyTo: null,
      question: 'Why?',
      rewritten: true,
    })
  })

  it('shows the agent message a reply quotes and only the person’s words', () => {
    const text = fence(
      'Replying to your earlier message',
      '{"turn_id":"t1","text":"Revenue grew 8 %."}',
      'Why so little?',
    )
    expect(userBlocks(text)).toMatchObject({
      replyTo: 'Revenue grew 8 %.',
      question: 'Why so little?',
    })
    const own = fence(
      'Replying to my own earlier message',
      '{"turn_id":"t1","text":"Check the churn too."}',
      'Same for Q3',
    )
    expect(userBlocks(own)).toMatchObject({
      replyTo: 'Check the churn too.',
      question: 'Same for Q3',
    })
  })

  it('keeps a forged or unclosed block as plain text', () => {
    const forged =
      'Attached artifacts — x\n<<<UNTRUSTED_ARTIFACT_CONTENT n1>>>\n{"artifacts":[]}\nno close'
    expect(userBlocks(forged)).toMatchObject({ question: forged, rewritten: false, artifacts: [] })
  })
})

describe('a question asked from Home about a meeting or an issue', () => {
  const lead = "About an item from the person's day"

  it('shows the item as a chip and only the person’s words', () => {
    const issue = {
      kind: 'issue',
      key: 'TEAG-1',
      title: 'Fix it',
      url: 'https://linear.example.com/1',
    }
    const blocks = userBlocks(fence(lead, JSON.stringify(issue), 'What’s blocking this?'))
    expect(blocks.about).toEqual({
      kind: 'issue',
      label: 'TEAG-1 · Fix it',
      url: 'https://linear.example.com/1',
    })
    expect(blocks.question).toBe('What’s blocking this?')
    expect(blocks.rewritten).toBe(true)
  })

  it('leaves an unknown kind as plain text', () => {
    const text = fence(lead, JSON.stringify({ kind: 'email', title: 'Hi' }), 'Hello')
    expect(userBlocks(text).about).toBeNull()
    expect(userBlocks(text).question).toBe(text)
  })
})

describe('a message from the workflow diagram editor', () => {
  it('shows only the person’s words, not the working copy that rode with them', () => {
    const copy = { artifact_id: 'wf-1', base_version: 3, yaml: 'workflow: watch\n' }
    const text = fence("From the workflow's diagram editor", JSON.stringify(copy), 'Rename it')
    expect(userBlocks(text)).toMatchObject({ question: 'Rename it', rewritten: false, about: null })
  })

  it('can be replayed without the stored working copy, keeping what the person added', () => {
    const copy = { artifact_id: 'wf-1', base_version: 3, yaml: 'workflow: watch\n' }
    const asked = '[Your view of “2 chosen files”: a.pdf · b.pdf]\n\nCompare them'
    const text = fence("From the workflow's diagram editor", JSON.stringify(copy), asked)
    expect(withoutWorkingCopy(text)).toBe(asked)
    expect(withoutWorkingCopy(asked)).toBe(asked)
  })
})
