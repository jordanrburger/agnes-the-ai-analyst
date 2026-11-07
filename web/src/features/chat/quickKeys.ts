import { digitFromKeyCode } from '@keboola/design'

export type QuickKey =
  | { kind: 'digit'; digit: number }
  | { kind: 'enter' }
  | { kind: 'escape'; fromField: boolean }

export type QuickKeyEvent = Pick<
  KeyboardEvent,
  | 'key'
  | 'code'
  | 'altKey'
  | 'ctrlKey'
  | 'metaKey'
  | 'shiftKey'
  | 'repeat'
  | 'isComposing'
  | 'target'
>

export type ApprovalChoice = 'allow' | 'deny'

const isField = (target: EventTarget | null) =>
  target instanceof HTMLElement &&
  (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName))

export const quickKey = (event: QuickKeyEvent): QuickKey | null => {
  if (event.altKey || event.ctrlKey || event.metaKey || event.repeat || event.isComposing)
    return null
  if (event.key === 'Escape') return { kind: 'escape', fromField: isField(event.target) }
  if (event.shiftKey || isField(event.target)) return null
  if (event.key === 'Enter') return { kind: 'enter' }
  const digit = digitFromKeyCode(event.code)
  return digit === null ? null : { kind: 'digit', digit }
}

export const approvalChoice = (key: QuickKey | null): ApprovalChoice | null => {
  if (key === null) return null
  if (key.kind === 'escape') return 'deny'
  if (key.kind !== 'digit') return null
  if (key.digit === 1) return 'allow'
  if (key.digit === 2) return 'deny'
  return null
}
