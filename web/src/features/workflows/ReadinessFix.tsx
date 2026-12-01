import { Button } from '@keboola/design'
import { createContext, useContext } from 'react'
import { AppLink, type NoteAction } from '../../patterns'
import { fixHref } from './readiness'
import type { WorkflowCheck } from './types'

export type CheckActions = (check: WorkflowCheck) => readonly NoteAction[] | null

const CheckActionsContext = createContext<CheckActions | null>(null)

export const CheckActionsProvider = CheckActionsContext.Provider

function FixAction({ action, onAction }: { action: NoteAction; onAction?: () => void }) {
  if (action.href !== undefined)
    return (
      <Button variant="secondary" size="small" asChild>
        <AppLink href={action.href} onClick={onAction}>
          {action.label}
        </AppLink>
      </Button>
    )
  const { onClick } = action
  return (
    <Button
      type="button"
      variant="secondary"
      size="small"
      onClick={() => {
        onAction?.()
        onClick()
      }}
    >
      {action.label}
    </Button>
  )
}

export function CheckFix({
  check,
  withMessage = true,
  onAction,
}: {
  check: WorkflowCheck
  withMessage?: boolean
  onAction?: () => void
}) {
  const actionsFor = useContext(CheckActionsContext)
  const given = actionsFor?.(check) ?? null
  const href = given ? null : fixHref(check.fix_link, window.location.pathname)
  const actions: readonly NoteAction[] = given ?? (href ? [{ label: 'Fix this', href }] : [])
  const steps = check.steps ?? []
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      {withMessage && <span>{check.message}</span>}
      {steps.length > 0 && (
        <span className="tw:text-sm">{`Affects: ${steps.map((step) => step.label).join(', ')}`}</span>
      )}
      {check.fix_text && <span className="tw:text-sm">{check.fix_text}</span>}
      {actions.length > 0 && (
        <div className="tw:flex tw:flex-wrap tw:gap-2">
          {actions.map((action) => (
            <FixAction key={action.label} action={action} onAction={onAction} />
          ))}
        </div>
      )}
    </div>
  )
}
