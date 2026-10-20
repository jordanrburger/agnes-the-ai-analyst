import { describe, expect, it, vi } from 'vitest'
import type { NextStep } from './format'
import { nextStepNoteAction } from './next-step-action'

const context = () => ({
  isAdmin: false,
  canDecide: true,
  approve: vi.fn(),
  reject: vi.fn(),
  requeue: vi.fn(),
})

const step = (action: NextStep['action']): NextStep => ({ label: 'l', detail: 'd', action })

describe('nextStepNoteAction', () => {
  it('has no control for a step that only gives guidance', () => {
    expect(nextStepNoteAction(step(undefined), context())).toBeUndefined()
  })

  it('wires approve, reject and requeue to their handlers', () => {
    const ctx = context()
    nextStepNoteAction(step({ kind: 'approve', label: 'Approve' }), ctx)?.onClick?.()
    nextStepNoteAction(step({ kind: 'reject', label: 'Reject' }), ctx)?.onClick?.()
    nextStepNoteAction(step({ kind: 'requeue', label: 'Re-run checks' }), ctx)?.onClick?.()
    expect([ctx.approve, ctx.reject, ctx.requeue].map((fn) => fn.mock.calls.length)).toEqual([
      1, 1, 1,
    ])
  })

  it('hides approve and reject from a viewer who cannot decide, but not the re-run', () => {
    const ctx = { ...context(), canDecide: false }
    expect(nextStepNoteAction(step({ kind: 'approve', label: 'Approve' }), ctx)).toBeUndefined()
    expect(nextStepNoteAction(step({ kind: 'reject', label: 'Reject' }), ctx)).toBeUndefined()
    expect(nextStepNoteAction(step({ kind: 'requeue', label: 'Re-run' }), ctx)).toBeDefined()
  })

  it('shows the Access link to admins only', () => {
    const link = step({ kind: 'link', label: 'Share Finance', href: '/admin/access' })
    expect(nextStepNoteAction(link, context())).toBeUndefined()
    expect(nextStepNoteAction(link, { ...context(), isAdmin: true })).toEqual({
      label: 'Share Finance',
      href: '/admin/access',
    })
  })
})
