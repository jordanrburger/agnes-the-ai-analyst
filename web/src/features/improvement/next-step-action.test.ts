import { describe, expect, it, vi } from 'vitest'
import type { NextStep } from './format'
import { nextStepNoteActions } from './next-step-action'

const context = () => ({
  isAdmin: false,
  canDecide: true,
  canEdit: true,
  approve: vi.fn(),
  reject: vi.fn(),
  edit: vi.fn(),
  requeue: vi.fn(),
})

const step = (action: NextStep['action'], secondaryAction?: NextStep['action']): NextStep => ({
  label: 'l',
  detail: 'd',
  action,
  secondaryAction,
})

describe('nextStepNoteActions', () => {
  it('has no control for a step that only gives guidance', () => {
    expect(nextStepNoteActions(step(undefined), context())).toEqual([])
  })

  it('wires approve, reject, edit and requeue to their handlers', () => {
    const ctx = context()
    const actions = [
      step({ kind: 'approve', label: 'Approve' }),
      step({ kind: 'reject', label: 'Reject' }),
      step({ kind: 'edit', label: 'Edit statement' }),
      step({ kind: 'requeue', label: 'Re-run checks' }),
    ].flatMap((each) => nextStepNoteActions(each, ctx))
    actions.forEach((action) => action.onClick?.())
    expect(
      [ctx.approve, ctx.reject, ctx.edit, ctx.requeue].map((fn) => fn.mock.calls.length),
    ).toEqual([1, 1, 1, 1])
  })

  it('lists the primary action before the secondary one', () => {
    const actions = nextStepNoteActions(
      step({ kind: 'reject', label: 'Reject' }, { kind: 'edit', label: 'Edit statement' }),
      context(),
    )
    expect(actions.map((action) => action.label)).toEqual(['Reject', 'Edit statement'])
  })

  it('hides approve and reject from a viewer who cannot decide, but not the re-run', () => {
    const ctx = { ...context(), canDecide: false }
    expect(nextStepNoteActions(step({ kind: 'approve', label: 'Approve' }), ctx)).toEqual([])
    expect(nextStepNoteActions(step({ kind: 'reject', label: 'Reject' }), ctx)).toEqual([])
    expect(nextStepNoteActions(step({ kind: 'requeue', label: 'Re-run' }), ctx)).toHaveLength(1)
  })

  it('hides the edit when the statement cannot be edited now', () => {
    const ctx = { ...context(), canEdit: false }
    expect(nextStepNoteActions(step({ kind: 'edit', label: 'Edit statement' }), ctx)).toEqual([])
  })

  it('shows the Access link to admins only', () => {
    const link = step({ kind: 'link', label: 'Share Finance', href: '/admin/access' })
    expect(nextStepNoteActions(link, context())).toEqual([])
    expect(nextStepNoteActions(link, { ...context(), isAdmin: true })).toEqual([
      { label: 'Share Finance', href: '/admin/access' },
    ])
  })
})
