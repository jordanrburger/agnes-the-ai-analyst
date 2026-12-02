import { digitFromKeyCode } from '@keboola/design'
import type { ApprovalChoice } from './model'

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

export type ApprovalKey = ApprovalChoice | 'change'

export const approvalChoice = (
  key: QuickKey | null,
  sessionAllowed = false,
  changeable = false,
): ApprovalKey | null => {
  if (key === null) return null
  if (key.kind === 'escape') return 'deny'
  if (key.kind !== 'digit') return null
  const choices: readonly ApprovalKey[] = [
    'allow',
    ...(sessionAllowed ? (['allow_session'] as const) : []),
    'deny',
    ...(changeable ? (['change'] as const) : []),
  ]
  return choices[key.digit - 1] ?? null
}

export const changeDigit = (sessionAllowed: boolean) => (sessionAllowed ? 4 : 3)

export type PlanChoice = 'start' | 'change' | 'cancel'

export const planChoice = (key: QuickKey | null): PlanChoice | null => {
  if (key === null) return null
  if (key.kind === 'escape') return 'cancel'
  if (key.kind !== 'digit') return null
  return key.digit === 1 ? 'start' : key.digit === 2 ? 'change' : key.digit === 3 ? 'cancel' : null
}

export type ClarifyAction =
  | { kind: 'pick'; index: number }
  | { kind: 'own' }
  | { kind: 'next' }
  | { kind: 'skip' }
  | { kind: 'back-to-card' }

export const clarifyAction = (key: QuickKey | null, optionCount: number): ClarifyAction | null => {
  if (key === null) return null
  if (key.kind === 'escape') return key.fromField ? { kind: 'back-to-card' } : { kind: 'skip' }
  if (key.kind === 'enter') return { kind: 'next' }
  if (key.digit <= optionCount) return { kind: 'pick', index: key.digit - 1 }
  return key.digit === optionCount + 1 ? { kind: 'own' } : null
}

export const startsOwnAnswer = (event: QuickKeyEvent) =>
  quickKey(event) === null &&
  event.key.length === 1 &&
  event.key !== ' ' &&
  !event.altKey &&
  !event.ctrlKey &&
  !event.metaKey &&
  !isField(event.target)
