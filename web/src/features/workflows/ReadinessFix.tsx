import { Button } from '@keboola/design'
import { AppLink } from '../../patterns'
import { safeFixPath } from './readiness'
import type { WorkflowCheck } from './types'

export function CheckFix({
  check,
  withMessage = true,
}: {
  check: WorkflowCheck
  withMessage?: boolean
}) {
  const href = safeFixPath(check.fix_link)
  const steps = check.steps ?? []
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      {withMessage && <span>{check.message}</span>}
      {steps.length > 0 && (
        <span className="tw:text-sm">{`Affects: ${steps.map((step) => step.label).join(', ')}`}</span>
      )}
      {check.fix_text && <span className="tw:text-sm">{check.fix_text}</span>}
      {href && (
        <Button variant="secondary" size="small" asChild>
          <AppLink href={href}>Fix this</AppLink>
        </Button>
      )}
    </div>
  )
}
