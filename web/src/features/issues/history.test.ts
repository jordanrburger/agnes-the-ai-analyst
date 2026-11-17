import { describe, expect, it } from 'vitest'
import { actorEmail, heldAfter, moveReason, moveText, type MoveLine } from './IssueResponderPanel'
import type { IssueQueueRow } from './types'
import { reporterEmail, reporterName } from './via'

function move(fields: Partial<MoveLine> & Pick<MoveLine, 'move'>): MoveLine {
  return { to_name: 'Data team', from_name: null, actor: null, ...fields }
}

describe('moveText', () => {
  it('reads name first, then the event, with no trailing by', () => {
    expect(moveText(move({ move: 'triage' }), true)).toBe(
      'Triage assigned it to Data team · the automated answer first',
    )
    expect(moveText(move({ move: 'triage' }))).toBe('Triage assigned it to Data team')
    expect(moveText(move({ move: 'answer_solved', actor: 'Answer bot' }))).toBe(
      'Answer bot answered · waiting on the reporter',
    )
    expect(
      moveText(move({ move: 'answer_routed', reason: 'the reporter asked for a person' })),
    ).toBe('The reporter asked for a person · with Data team')
    expect(moveText(move({ move: 'await_reporter', actor: 'Dana Novak' }))).toBe(
      'Dana Novak marked it waiting on the reporter',
    )
    expect(moveText(move({ move: 'reporter_replied', actor: 'Ann' }))).toBe(
      'The reporter replied · back to open',
    )
  })

  it('names a person without a name by email, and an unknown actor not at all', () => {
    const byEmail = move({
      move: 'await_reporter',
      actor: 'dana@example.com',
      actor_email: 'dana@example.com',
    })
    expect(moveText(byEmail)).toBe('dana@example.com marked it waiting on the reporter')
    expect(actorEmail(byEmail)).toBeUndefined()
    expect(actorEmail({ ...byEmail, actor: 'Dana Novak' })).toBe('dana@example.com')
    expect(moveText(move({ move: 'await_reporter' }))).toBe('Marked waiting on the reporter')
  })

  it('keeps what follows the cause of an ended hold as its reason', () => {
    const routed = move({
      move: 'answer_routed',
      reason: 'the reporter asked for a person; the reporter is the only member',
    })
    expect(moveReason(routed)).toBe('the reporter is the only member')
    expect(moveReason(move({ move: 'answer_routed', reason: 'no automated answer in time' }))).toBe(
      null,
    )
    expect(moveReason(move({ move: 'reassign', reason: 'not ours' }))).toBe('not ours')
  })
})

describe('heldAfter', () => {
  it('marks the triage a hold followed, or one still holding', () => {
    const triage = move({ move: 'triage' })
    expect(heldAfter([triage, move({ move: 'answer_solved' })], false)).toEqual([true, false])
    expect(heldAfter([triage, move({ move: 'reassign' })], true)).toEqual([false, false])
    expect(heldAfter([triage], true)).toEqual([true])
    expect(heldAfter([triage], false)).toEqual([false])
  })
})

describe('reporterName', () => {
  const row = {
    created_by: 'u1',
    created_by_email: 'dana@example.com',
    via: null,
  } as IssueQueueRow

  it('shows the name with the email on hover, else the email', () => {
    expect(reporterName({ ...row, created_by_name: 'Dana Novak' })).toBe('Dana Novak')
    expect(reporterEmail({ ...row, created_by_name: 'Dana Novak' })).toBe('dana@example.com')
    expect(reporterName(row)).toBe('dana@example.com')
    expect(reporterEmail(row)).toBeUndefined()
  })

  it('keeps the connector suffix and its poster', () => {
    const via = { connector_id: 'c1', name: 'Helpdesk' }
    expect(reporterName({ ...row, created_by_name: 'Dana Novak', via })).toBe(
      'Dana Novak via Helpdesk',
    )
    expect(reporterName({ ...row, external_reporter: { name: 'Guest' }, via })).toBe(
      'Guest via Helpdesk',
    )
  })
})
