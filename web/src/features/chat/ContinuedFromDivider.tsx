import { ButtonInline, Separator } from '@keboola/design'
import { momentText } from '../../patterns/moment'
import type { ContinuedFrom } from './model'

export const ContinuedFromDivider = ({
  continued,
  onView,
}: {
  continued: ContinuedFrom
  onView: (() => void) | null
}) => {
  const moment = momentText(continued.at)
  const when = moment ? ` · ${moment}` : ''
  return (
    <div className="tw:flex tw:flex-col tw:items-center tw:gap-1 tw:text-center tw:text-sm tw:text-muted-foreground">
      <Separator label={`Continued from ${continued.sourceTitle}${when}`} />
      {onView && (
        <ButtonInline color="link" onClick={onView}>
          View
        </ButtonInline>
      )}
    </div>
  )
}
