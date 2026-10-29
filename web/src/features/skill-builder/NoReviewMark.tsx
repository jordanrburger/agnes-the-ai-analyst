import { Tooltip, TooltipProvider } from '@keboola/design'
import { TriangleAlertIcon } from '@keboola/design/icons'
import { NO_REVIEW_TEXT } from './types'

export function NoReviewMark() {
  return (
    <TooltipProvider>
      <Tooltip tooltip={NO_REVIEW_TEXT} placement="bottom">
        <span tabIndex={0} role="img" aria-label={NO_REVIEW_TEXT} className="tw:inline-flex">
          <TriangleAlertIcon aria-hidden className="tw:size-4 tw:text-warning" />
        </span>
      </Tooltip>
    </TooltipProvider>
  )
}
