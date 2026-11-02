import { describe, expect, it } from 'vitest'
import type { Decision } from './api'
import { createBody, emptyForm, formFromDecision, replaceable, updateBody } from './decisions'

const decision = (over: Partial<Decision> = {}): Decision => ({
  id: 'd1',
  artifact_id: 'a1',
  created_at: '2026-10-01T10:00:00Z',
  updated_at: '2026-10-01T10:00:00Z',
  decided_at: '2026-10-01T10:00:00Z',
  outcome: 'accepted',
  title: 'Ship v2',
  statement: '',
  rationale: '',
  source_threads: [],
  superseded: false,
  ...over,
})

describe('artifact decisions', () => {
  it('drops empty optional fields on create', () => {
    expect(createBody({ ...emptyForm(), title: ' Ship ' })).toEqual({
      title: 'Ship',
      outcome: 'accepted',
      statement: '',
      rationale: '',
      source_thread_ids: [],
    })
  })

  it('sends the decided-on date on edit only when it changed', () => {
    const form = formFromDecision(decision())
    expect(updateBody(form)).not.toHaveProperty('decided_at')
    expect(updateBody({ ...form, decidedOn: '2026-10-05' }).decided_at).toBe('2026-10-05')
  })

  it('offers only live accepted decisions to replace, never itself', () => {
    const rows = [
      decision(),
      decision({ id: 'd2', outcome: 'rejected' }),
      decision({ id: 'd3', superseded: true }),
    ]
    expect(replaceable(rows, { ...emptyForm(), id: 'd1' }).map((d) => d.id)).toEqual([])
    expect(replaceable(rows, emptyForm()).map((d) => d.id)).toEqual(['d1'])
  })
})
