import { useQuery } from '@tanstack/react-query'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { formatNumber } from '../../patterns/numberFormat'
import { ProseInline } from '../../patterns/ProseInline'
import { LoadingRows } from './YourDay'
import { Timestamp } from '../../patterns'
import { FactLine, type LineFact } from '../../patterns/FactLine'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { clock, toDate } from '../../patterns'
import { PINS_KEY, type HomePin, type homeDashboardApi } from './api'
import type { useHomeSummary } from './HomePage'
import { dayGroups, tasksGroup } from './HomePage'
import { sectionOn, type HomeLayout } from './homeLayout'
import type { DayItem } from './dayModel'
import { useLivePins } from './livePins'
import { useMonitoringHome } from './MonitoringHome'
import { tileLabel, tileView } from './tileView'
import { UP_NEXT_ID, plainTitle, triage } from './UpNext'

const NUMBERS_ANCHOR = '#home-numbers'

export function briefFacts({
  flagged,
  tracked,
  needs,
  calm,
  meeting,
  pinned,
  first,
  linked = true,
}: {
  flagged: string[]
  tracked: number
  needs: number
  calm: boolean
  meeting?: { title: string; at: string }
  pinned: number
  first?: string
  linked?: boolean
}): LineFact[] {
  if (!pinned && !needs)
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
  if (needs)
    facts.push({
      id: 'needs',
      text: `${pluralize(needs, flagged.length > 0 ? 'other thing' : 'thing')} ${pluralWord(needs, 'needs', 'need')} you${first && flagged.length === 0 ? `, starting with ${first}` : ''}`,
      href: linked ? `#${UP_NEXT_ID}` : undefined,
    })
  else if (calm) facts.push({ id: 'needs', text: 'nothing needs you right now' })
  if (meeting) facts.push({ id: 'meeting', text: `${meeting.title} starts at ${meeting.at}` })
  return facts
}

function firstTitle(items: DayItem[]): string | undefined {
  const title = items.find(
    (item) => item.kind !== 'inbox' || item.item.kind !== 'monitoring_finding',
  )?.title
  return title ? plainTitle(title) : undefined
}

export function standCounts(pins: HomePin[], attention: (pin: HomePin) => boolean) {
  let onTarget = 0
  let belowTarget = 0
  for (const pin of pins) {
    if (!pin.available || !pin.last_value) continue
    const view = tileView(pin.last_value)
    if (view.state.kind !== 'ready') continue
    if (view.state.planTone === 'good') onTarget += 1
    if (view.state.planTone === 'bad') belowTarget += 1
  }
  return { attention: pins.filter(attention).length, onTarget, belowTarget }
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
  const live = useLivePins(client)
  const group = home.needs.group
  const meetings = dayGroups(home.summary, layout)[0]
  const tasks = tasksGroup(home.summary)
  const tiers = triage({ needs: group, meetings, tasks, now })
  const settled =
    group.state !== 'loading' &&
    tasks.state !== 'loading' &&
    meetings?.state !== 'loading' &&
    !pins.isPending &&
    (!monitoring || monitoring.settled)
  if (!settled)
    return (
      <section className="landing-stand" aria-busy="true" aria-label="Where you stand">
        <p className="landing-stand__title">Where you stand</p>
        <LoadingRows count={2} />
      </section>
    )
  const list = pins.data?.pins ?? []
  const flagged = monitoring
    ? list
        .filter((pin) => monitoring.attention(pin))
        .map((pin) => tileLabel(pin.query_name, pin.query_description))
    : []
  const tracked = monitoring ? list.filter((pin) => monitoring.tracks(pin)).length : 0
  const next = tiers.coming.find((item) => item.kind === 'meeting')
  const start = next?.kind === 'meeting' ? toDate(next.start) : null
  const facts = briefFacts({
    flagged,
    tracked,
    needs: tiers.needs.filter((item) => {
      if (item.kind !== 'inbox' || item.item.kind !== 'monitoring_finding') return true
      if (item.item.target_id && monitoring?.findingSettled(item.item.target_id)) return false
      const name = item.item.target_id
        ? monitoring?.describeFinding(item.item.target_id)?.name
        : undefined
      return !name || !flagged.includes(name)
    }).length,
    calm: group.state === 'ready' && tasks.state !== 'error' && meetings?.state !== 'error',
    meeting: next && start ? { title: next.title, at: clock(start) } : undefined,
    pinned: list.length,
    first: firstTitle(tiers.needs),
    linked: sectionOn(layout, 'triage'),
  })
  const counts = standCounts(live.pins, (pin) => !!monitoring?.attention(pin))
  const chips = [
    counts.attention > 0 && {
      key: 'attention',
      tone: 'bad',
      text: `${pluralize(counts.attention, 'number')} ${pluralWord(counts.attention, 'needs', 'need')} attention`,
    },
    counts.onTarget > 0 && {
      key: 'on',
      tone: 'good',
      text: `${formatNumber(counts.onTarget)} on target`,
    },
    counts.belowTarget > 0 && {
      key: 'below',
      tone: 'bad',
      text: `${formatNumber(counts.belowTarget)} below target`,
    },
  ].filter((chip): chip is { key: string; tone: string; text: string } => !!chip)
  const summary = monitoring?.summary
  return (
    <section className="landing-stand" aria-labelledby="landing-stand-title">
      <div className="landing-stand__head">
        <AgentAvatar seed="agnes" kind="default" size={24} />
        <h2 id="landing-stand-title" className="landing-stand__title">
          Where you stand
        </h2>
        {chips.length > 0 && (
          <span className="landing-stand__chips">
            {chips.map((chip) => (
              <span key={chip.key} className="landing-stand__chip" data-tone={chip.tone}>
                {chip.text}
              </span>
            ))}
          </span>
        )}
      </div>
      {summary && (
        <div className="landing-stand__summary">
          <ProseInline source={summary} />
        </div>
      )}
      <FactLine facts={facts} label="Today" />
      {monitoring?.lastCheckedAt && (
        <p className="landing-stand__meta">
          Agnes checked your numbers <Timestamp value={monitoring.lastCheckedAt} mode="relative" />
          {summary ? '. This is Agnes’s read, not a verified figure.' : null}
        </p>
      )}
    </section>
  )
}
