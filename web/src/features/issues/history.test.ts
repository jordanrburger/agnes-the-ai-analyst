import { describe, expect, it } from 'vitest'
import {
  MOVE_KIND_LABELS,
  actorEmail,
  heldAfter,
  moveReason,
  moveText,
  type MoveLine,
} from './IssueResponderPanel'
import type { IssueQueueRow } from './types'
import { reporterEmail, reporterName } from './via'

function move(fields: Partial<MoveLine> & Pick<MoveLine, 'move'>): MoveLine {
  return { to_name: 'Data team', from_name: null, actor: null, ...fields }
}

describe('moveText', () => {
  it('never ends a line with who acted', () => {
    for (const kind of Object.keys(MOVE_KIND_LABELS)) {
      const text = moveText(move({ move: kind, actor: 'Dana Novak' }))
      expect(text.endsWith('Dana Novak')).toBe(false)
      expect(text).not.toContain('by Dana Novak')
    }
  })

  it('shows the email on the name only when the name is not the email', () => {
    const named = move({ move: 'resolve', actor: 'Dana Novak', actor_email: 'dana@example.com' })
    expect(actorEmail(named)).toBe('dana@example.com')
    expect(actorEmail({ ...named, actor: 'dana@example.com' })).toBeUndefined()
    expect(moveText({ ...named, actor: null })).not.toContain('dana@example.com')
  })

  it('leads an ended hold with its cause and keeps the rest as the reason', () => {
    const routed = move({
      move: 'answer_routed',
      reason: 'the reporter asked for a person; the reporter is the only member',
    })
    expect(moveText(routed).toLowerCase()).toContain('the reporter asked for a person')
    expect(moveText(routed)).not.toContain('the only member')
    expect(moveReason(routed)).toBe('the reporter is the only member')
    expect(moveReason({ ...routed, reason: 'no automated answer in time' })).toBeNull()
    expect(moveReason(move({ move: 'reassign', reason: 'not ours' }))).toBe('not ours')
  })

  it('says more on a triage a hold followed', () => {
    const triage = move({ move: 'triage' })
    expect(moveText(triage, true)).not.toBe(moveText(triage))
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

  it('prefers the name, with the email on hover, else the email', () => {
    expect(reporterName({ ...row, created_by_name: 'Dana Novak' })).toContain('Dana Novak')
    expect(reporterEmail({ ...row, created_by_name: 'Dana Novak' })).toBe('dana@example.com')
    expect(reporterName(row)).toContain('dana@example.com')
    expect(reporterEmail(row)).toBeUndefined()
  })

  it('gives the deleted account flag precedence over the saved email', () => {
    const deleted = { ...row, created_by_deleted: true }
    expect(reporterName(deleted)).toBe('Deleted user')
    expect(reporterEmail({ ...deleted, created_by_name: 'Dana Novak' })).toBeUndefined()
  })

  it('keeps synthetic and unnamed connector reporters distinct', () => {
    const unnamed = { ...row, created_by_email: null }
    expect(reporterName({ ...unnamed, created_by: 'system:session-analysis' })).toBe(
      'Session analysis',
    )
    expect(
      reporterName({
        ...unnamed,
        source_surface: 'connector',
        via: { connector_id: 'c1', name: 'Helpdesk' },
      }),
    ).toBe('External reporter via Helpdesk')
    expect(reporterName({ ...unnamed, source_surface: 'connector' })).toBe('External reporter')
    expect(reporterName(unnamed)).toBe('—')
  })

  it('keeps the connector poster over the account name', () => {
    const via = { connector_id: 'c1', name: 'Helpdesk' }
    const posted = {
      ...row,
      created_by_name: 'Dana Novak',
      external_reporter: { name: 'Guest' },
      via,
    }
    expect(reporterName(posted)).toContain('Guest')
    expect(reporterName(posted)).not.toContain('Dana Novak')
    expect(reporterEmail(posted)).toBeUndefined()
  })
})
