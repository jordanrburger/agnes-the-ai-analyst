import type { KeyHint } from '../../patterns'

const STEP_LINE = /^([^\S\r\n]*)(?:\d+[.)]|[-*•])\s+\S/gm

export const planStepCount = (plan: string) => {
  const indents = Array.from(plan.matchAll(STEP_LINE), (match) => (match[1] ?? '').length)
  const outermost = Math.min(...indents)
  return indents.filter((indent) => indent === outermost).length
}

export const PLAN_COPY = {
  approveLabel: 'Start',
  requestChangesLabel: 'Change the plan',
  cancelLabel: 'Back',
  closeLabel: 'Cancel the plan',
  changeRequestPlaceholder: 'What should change? For example: skip step 3',
  changeRequestSubmitLabel: 'Send the change',
} as const

export const planHints = (editing: boolean): KeyHint[] =>
  editing
    ? [
        { keys: ['↵'], label: 'send the change' },
        { keys: ['Esc'], label: 'back' },
      ]
    : [
        { keys: ['1'], label: 'start' },
        { keys: ['2'], label: 'change the plan' },
        { keys: ['3', 'Esc'], label: 'cancel' },
      ]
