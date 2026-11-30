import type { NoteAction } from '../../patterns'
import type { NextStep, NextStepAction } from './format'

export interface NextStepContext {
  isAdmin: boolean
  canDecide: boolean
  canEdit: boolean
  holdApprove?: boolean
  inHeader?: ReadonlySet<NextStepAction['kind']>
  approve: () => void
  reject: () => void
  edit: () => void
  requeue: () => void
}

function noteAction(action: NextStepAction, context: NextStepContext): NoteAction | undefined {
  if (context.inHeader?.has(action.kind)) return undefined
  if (action.kind === 'link')
    return context.isAdmin ? { label: action.label, href: action.href } : undefined
  if (action.kind === 'requeue') return { label: action.label, onClick: context.requeue }
  if (action.kind === 'edit')
    return context.canEdit ? { label: action.label, onClick: context.edit } : undefined
  if (!context.canDecide) return undefined
  if (action.kind === 'approve' && context.holdApprove) return undefined
  return {
    label: action.label,
    onClick: action.kind === 'approve' ? context.approve : context.reject,
  }
}

export function nextStepNoteActions(step: NextStep, context: NextStepContext): NoteAction[] {
  return [step.action, step.secondaryAction].flatMap((action) => {
    const mapped = action ? noteAction(action, context) : undefined
    return mapped ? [mapped] : []
  })
}
