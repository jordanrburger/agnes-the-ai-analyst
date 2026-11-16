import { Button, ButtonInline } from '@keboola/design'
import { X } from '@keboola/design/icons'
import { Note, StatusMark, TagChip } from '../../patterns'
import { IconButton } from '../../patterns/IconButton'
import { AppLink } from '../../patterns/AppLink'
import { useComputer, useHand } from './api'
import { closeDock, computerPageHref, currentPath } from './dock'
import { ComputerScreen, type ScreenFollow } from './ComputerScreen'
import { HandRequestCard } from './HandRequestCard'
import {
  BROWSER_UNKNOWN_HEADING,
  BROWSER_UNKNOWN_NOTE,
  NO_BROWSER_HEADING,
  NO_BROWSER_NOTE,
  computerOrigin,
  computerStatus,
  handControl,
  hasNoBrowser,
  hasUnknownBrowser,
  screenLine,
} from './model'

export function ComputerDock({
  computerId,
  embedded = false,
  follow,
}: {
  computerId: string
  embedded?: boolean
  follow?: ScreenFollow
}) {
  const query = useComputer(computerId)
  const hand = useHand()
  const computer = query.data
  if (!computer) return null
  const status = computerStatus(computer, true)
  const control = handControl(computer)
  const sites = computer.allowed_sites ?? []
  return (
    <section className="computer-dock tw:flex tw:flex-col tw:gap-2 tw:pb-4" aria-label="Computer">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <strong>{computer.name}</strong>
        <StatusMark tone={status.tone} label={status.label} />
        <span className="tw:ml-auto tw:flex tw:items-center tw:gap-3">
          {control.shown ? (
            control.hold ? (
              <Button
                variant="primary"
                size="small"
                disabled={hand.give.isPending}
                onClick={() => hand.give.mutate(computer)}
              >
                {hand.give.isPending ? 'Handing back…' : 'Hand back'}
              </Button>
            ) : (
              <Button
                size="small"
                disabled={hand.take.isPending}
                disabledReason={control.disabledReason}
                onClick={() => hand.take.mutate(computer)}
              >
                {hand.take.isPending ? 'Taking control…' : 'Take control'}
              </Button>
            )
          ) : null}
          <ButtonInline variant="link-reverse" asChild>
            <AppLink href={computerPageHref(computer.id, currentPath())}>Full page</AppLink>
          </ButtonInline>
          {embedded ? null : (
            <IconButton
              variant="invisible"
              size="small"
              label="Hide the computer"
              onClick={closeDock}
            >
              <X aria-hidden />
            </IconButton>
          )}
        </span>
      </div>
      <HandRequestCard
        computer={computer}
        blockedReason={control.disabledReason}
        onTake={() => hand.take.mutate(computer)}
      />
      {hasNoBrowser(computer) ? (
        <Note tone="warn" heading={NO_BROWSER_HEADING}>
          {NO_BROWSER_NOTE}
        </Note>
      ) : null}
      {hasUnknownBrowser(computer) ? (
        <Note tone="neutral" heading={BROWSER_UNKNOWN_HEADING}>
          {BROWSER_UNKNOWN_NOTE}
        </Note>
      ) : null}
      <Note tone="neutral">{screenLine(computer)}</Note>
      <ComputerScreen computer={computer} follow={follow} />
      <div className="tw:flex tw:flex-wrap tw:gap-1" aria-label="Allowed sites">
        {sites.length > 0 ? (
          sites.map((site) => <TagChip key={site}>{computerOrigin(site)}</TagChip>)
        ) : (
          <TagChip>Any site</TagChip>
        )}
      </div>
    </section>
  )
}
