import type { NoteAction } from '../../patterns'
import type { NextStep } from './format'

export interface NextStepContext {
  isAdmin: boolean
  canDecide: boolean
  approve: () => void
  reject: () => void
  requeue: () => void
}

export function nextStepNoteAction(
  step: NextStep,
  context: NextStepContext,
): NoteAction | undefined {
  const action = step.action
  if (!action) return undefined
  if (action.kind === 'link')
    return context.isAdmin ? { label: action.label, href: action.href } : undefined
  if (action.kind === 'requeue') return { label: action.label, onClick: context.requeue }
  if (!context.canDecide) return undefined
  return {
    label: action.label,
    onClick: action.kind === 'approve' ? context.approve : context.reject,
  }
}
