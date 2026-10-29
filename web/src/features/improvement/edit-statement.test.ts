import { describe, expect, it } from 'vitest'
import {
  canEditStatement,
  statementEditBody,
  statementEditChanged,
  statementEditMessage,
} from './edit-statement'

const proposal = {
  target_kind: 'memory',
  status: 'unverified',
  can_decide: true,
  title: 'Bench rule',
  statement: 'Bench means the is_bench flag.',
}

describe('canEditStatement', () => {
  it('allows a waiting memory proposal the viewer can decide', () => {
    expect(canEditStatement(proposal)).toBe(true)
    expect(canEditStatement({ ...proposal, status: 'drafted' })).toBe(true)
    expect(canEditStatement({ ...proposal, status: 'verified' })).toBe(true)
  })

  it.each([
    ['cannot decide', { can_decide: false }],
    ['checks running', { status: 'evaluating' }],
    ['applied', { status: 'applied' }],
    ['rejected', { status: 'rejected' }],
    ['semantic', { target_kind: 'semantic_model' }],
    ['source gap', { target_kind: 'source_gap' }],
  ])('refuses when %s', (_name, patch) => {
    expect(canEditStatement({ ...proposal, ...patch })).toBe(false)
  })
})

describe('statementEditChanged', () => {
  it('ignores whitespace-only differences', () => {
    expect(
      statementEditChanged(proposal, {
        title: proposal.title,
        statement: '  Bench means\n the is_bench   flag. ',
      }),
    ).toBe(false)
  })

  it('sees a changed statement or title', () => {
    expect(statementEditChanged(proposal, { title: proposal.title, statement: 'Other.' })).toBe(
      true,
    )
    expect(statementEditChanged(proposal, { title: 'New', statement: proposal.statement })).toBe(
      true,
    )
  })
})

describe('statementEditBody', () => {
  it('carries the statement the editor started from for the conflict check', () => {
    expect(statementEditBody(proposal, { title: 'T', statement: 'New.' })).toEqual({
      statement: 'New.',
      expected_statement: proposal.statement,
      title: 'T',
      expected_title: proposal.title,
      discard_original: false,
    })
  })

  it('asks to discard the original wording only when told to', () => {
    const draft = { title: proposal.title, statement: 'New.' }
    expect(statementEditBody(proposal, draft)).toMatchObject({ discard_original: false })
    expect(statementEditBody(proposal, draft, true)).toMatchObject({ discard_original: true })
  })

  it('leaves the title out when only the statement changed', () => {
    expect(statementEditBody(proposal, { title: proposal.title, statement: 'New.' })).toEqual({
      statement: 'New.',
      expected_statement: proposal.statement,
      discard_original: false,
    })
  })
})

describe('statementEditMessage', () => {
  it('says when the checks wait for the budget', () => {
    expect(statementEditMessage('budget_spent')).toContain('budget')
    expect(statementEditMessage('disabled')).toContain('off')
    expect(statementEditMessage('waiting')).toContain('next check run')
    expect(statementEditMessage('queued')).toContain('new statement')
  })
})
