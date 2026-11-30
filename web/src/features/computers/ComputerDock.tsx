import { Button, ButtonInline } from '@keboola/design'
import { Note, StatusMark, TagChip } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { useComputer, useHand } from './api'
import { computerPageHref, currentPath } from './dock'
import {
  ComputerScreen,
  NO_AGENT_SCREEN_TO_TAKE,
  useScreenPick,
  type ScreenFollow,
} from './ComputerScreen'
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
  type Computer,
} from './model'

export function ComputerDock({
  computerId,
  follow,
}: {
  computerId: string
  follow?: ScreenFollow
}) {
  const query = useComputer(computerId)
  const hand = useHand()
  const computer = query.data
  if (!computer) return null
  return <DockBody computer={computer} follow={follow} hand={hand} />
}

function DockBody({
  computer,
  follow,
  hand,
}: {
  computer: Computer
  follow?: ScreenFollow
  hand: ReturnType<typeof useHand>
}) {
  const pick = useScreenPick(computer, follow, true)
  const noScreen = pick.followOnly && !pick.shown ? NO_AGENT_SCREEN_TO_TAKE : undefined
  const askedBy = computer.hand_request?.session_id
  const askedHere = !askedBy || askedBy === follow?.sessionId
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
                disabledReason={control.disabledReason ?? noScreen}
                onClick={() => hand.take.mutate({ id: computer.id, display: pick.shown?.display })}
              >
                {hand.take.isPending ? 'Taking control…' : 'Take control'}
              </Button>
            )
          ) : null}
          <ButtonInline variant="link-reverse" asChild>
            <AppLink href={computerPageHref(computer.id, currentPath())}>Full page</AppLink>
          </ButtonInline>
        </span>
      </div>
      {askedHere ? (
        <HandRequestCard
          computer={computer}
          blockedReason={control.disabledReason ?? noScreen}
          onTake={() => hand.take.mutate(computer)}
        />
      ) : null}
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
      <ComputerScreen computer={computer} pick={pick} />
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
