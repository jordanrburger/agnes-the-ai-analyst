import { useQuery } from '@tanstack/react-query'
import { Timestamp } from '../../patterns'
import { FactLine, type LineFact } from '../../patterns/FactLine'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { clock, toDate } from '../../patterns'
import { PINS_KEY, type homeDashboardApi } from './api'
import type { useHomeSummary } from './HomePage'
import { dayGroups, tasksGroup } from './HomePage'
import type { HomeLayout } from './homeLayout'
import { useMonitoringHome } from './MonitoringHome'
import { tileLabel } from './tileView'
import { UP_NEXT_ID, upNextRows } from './UpNext'

const NUMBERS_ANCHOR = '#home-numbers'

export function briefFacts({
  flagged,
  tracked,
  upNext,
  calm,
  meeting,
  pinned,
}: {
  flagged: string[]
  tracked: number
  upNext: number
  calm: boolean
  meeting?: { title: string; at: string }
  pinned: number
}): LineFact[] {
  if (!pinned && !upNext)
    return [
      {
        id: 'welcome',
        text: 'pin the numbers you check every day and Agnes will check them each morning',
        href: NUMBERS_ANCHOR,
      },
    ]
  const facts: LineFact[] = []
  if (flagged.length === 1)
    facts.push({ id: 'numbers', text: `${flagged[0]} needs attention`, href: NUMBERS_ANCHOR })
  else if (flagged.length > 1)
    facts.push({
      id: 'numbers',
      text: `${pluralize(flagged.length, 'number')} need attention`,
      href: NUMBERS_ANCHOR,
    })
  else if (tracked > 0)
    facts.push({
      id: 'numbers',
      text: `your ${pluralize(tracked, 'number')} ${pluralWord(tracked, 'looks', 'look')} normal`,
      href: NUMBERS_ANCHOR,
    })
  if (upNext)
    facts.push({
      id: 'up-next',
      text: `${pluralize(upNext, 'thing')} ${pluralWord(upNext, 'is', 'are')} up next`,
      href: `#${UP_NEXT_ID}`,
    })
  else if (calm) facts.push({ id: 'up-next', text: 'nothing needs you right now' })
  if (meeting) facts.push({ id: 'meeting', text: `${meeting.title} starts at ${meeting.at}` })
  return facts
}

export function HomeBrief({
  client,
  home,
  layout,
  now,
}: {
  client: ReturnType<typeof homeDashboardApi>
  home: ReturnType<typeof useHomeSummary>
  layout: HomeLayout
  now: Date
}) {
  const monitoring = useMonitoringHome()
  const pins = useQuery({ queryKey: PINS_KEY, queryFn: client.pins })
  const needs = home.needs.group
  const meetings = dayGroups(home.summary, layout)[0]
  const tasks = tasksGroup(home.summary)
  const { rows } = upNextRows({ needs, meetings, tasks, now })
  const settled =
    needs.state !== 'loading' &&
    tasks.state !== 'loading' &&
    meetings?.state !== 'loading' &&
    !pins.isPending &&
    (!monitoring || monitoring.settled)
  if (!settled)
    return (
      <div className="landing-hero__brief" aria-busy="true">
        <p className="fact-line">&nbsp;</p>
        <p className="landing-hero__brief-meta">&nbsp;</p>
      </div>
    )
  const list = pins.data?.pins ?? []
  const flagged = monitoring
    ? list
        .filter((pin) => monitoring.attention(pin))
        .map((pin) => tileLabel(pin.query_name, pin.query_description))
    : []
  const tracked = monitoring ? list.filter((pin) => monitoring.tracks(pin)).length : 0
  const next = rows.find((row) => row.lane === 'meetings')?.item
  const start = next?.kind === 'meeting' ? toDate(next.start) : null
  const facts = briefFacts({
    flagged,
    tracked,
    upNext: rows.length,
    calm: needs.state === 'ready' && tasks.state !== 'error' && meetings?.state !== 'error',
    meeting: next && start ? { title: next.title, at: clock(start) } : undefined,
    pinned: list.length,
  })
  return (
    <div className="landing-hero__brief">
      <FactLine facts={facts} label="Today" />
      <p className="landing-hero__brief-meta">
        {monitoring?.lastCheckedAt ? (
          <>
            Agnes last checked your numbers{' '}
            <Timestamp value={monitoring.lastCheckedAt} mode="relative" />
          </>
        ) : (
          <>&nbsp;</>
        )}
      </p>
    </div>
  )
}
