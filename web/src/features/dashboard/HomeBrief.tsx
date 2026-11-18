import { ButtonInline } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { SidePanel } from '../../patterns/SidePanel'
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
import { tileLabel, tileStatus, tileView } from './tileView'
import { RAIL_SESSIONS_KEY } from '../../chrome/history/RailHistory'
import { agentResults, isResumableChat } from './model'
import { isNewcomer } from './starters'
import { useSettledHeight } from './lastShape'
import { START_ID, plainTitle, triage } from './UpNext'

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
      href: linked ? `#${START_ID}` : undefined,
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
  const counts = { attention: 0, onTarget: 0, closeToTarget: 0, offTarget: 0 }
  for (const pin of pins) {
    if (attention(pin)) {
      counts.attention += 1
      continue
    }
    if (!pin.available || !pin.last_value) continue
    const status = tileStatus(tileView(pin.last_value).state, false)
    if (status?.label === 'On target') counts.onTarget += 1
    if (status?.label === 'Close to target') counts.closeToTarget += 1
    if (status?.label === 'Off target') counts.offTarget += 1
  }
  return counts
}

export function HomeBrief({
  client,
  home,
  layout,
  now,
  isAdmin = true,
  brand = 'Agnes',
}: {
  client: ReturnType<typeof homeDashboardApi>
  home: ReturnType<typeof useHomeSummary>
  layout: HomeLayout
  now: Date
  isAdmin?: boolean
  brand?: string
}) {
  const monitoring = useMonitoringHome()
  const [reading, setReading] = useState(false)
  const pins = useQuery({ queryKey: PINS_KEY, queryFn: client.pins })
  const chats = useQuery({
    queryKey: RAIL_SESSIONS_KEY,
    queryFn: client.recentChats,
    select: (rows) => rows.filter(isResumableChat),
  })
  const live = useLivePins(client)
  const group = home.needs.group
  const meetings = dayGroups(home.summary, layout)[0]
  const tasks = tasksGroup(home.summary)
  const tiers = triage({ needs: group, meetings, tasks, now, isAdmin })
  const settled =
    group.state !== 'loading' &&
    tasks.state !== 'loading' &&
    meetings?.state !== 'loading' &&
    !pins.isPending &&
    !chats.isPending &&
    (!monitoring || monitoring.settled)
  const stable = useSettledHeight<HTMLElement>('brief', settled)
  if (!settled)
    return (
      <section
        className="landing-brief"
        aria-busy="true"
        aria-label="Where you stand"
        ref={stable.ref}
        style={stable.style}
      >
        <LoadingRows count={1} />
      </section>
    )
  const list = pins.data?.pins ?? []
  const newcomer =
    tiers.needs.length === 0 &&
    isNewcomer({
      pins: list,
      results: agentResults(home.summary.schedules),
      chats: chats.data ?? [],
    })
  if (newcomer)
    return (
      <section className="landing-brief" aria-label="Welcome" ref={stable.ref}>
        <p className="landing-brief__line">
          Welcome to {brand}. Ask your first question about your company’s data below. Your numbers,
          your agents’ work and what needs you will fill this page as you go.
        </p>
      </section>
    )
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
    linked: true,
  })
  const counts = standCounts(live.pins, (pin) => !!monitoring?.attention(pin))
  const target: LineFact[] = []
  const targetFacts = [
    counts.offTarget > 0 && {
      id: 'off',
      text: `${formatNumber(counts.offTarget)} off target`,
      href: NUMBERS_ANCHOR,
    },
    counts.closeToTarget > 0 && {
      id: 'close',
      text: `${formatNumber(counts.closeToTarget)} close to target`,
      href: NUMBERS_ANCHOR,
    },
  ]
  for (const fact of targetFacts) if (fact) target.push(fact)
  const line = target.length && !flagged.length ? [...target, ...facts] : facts
  const chips = [
    counts.attention > 0 && {
      key: 'attention',
      tone: 'bad',
      text: `${pluralize(counts.attention, 'number')} ${pluralWord(counts.attention, 'needs', 'need')} attention`,
    },
    counts.offTarget > 0 && {
      key: 'off',
      tone: 'bad',
      text: `${formatNumber(counts.offTarget)} off target`,
    },
    counts.closeToTarget > 0 && {
      key: 'close',
      tone: 'warn',
      text: `${formatNumber(counts.closeToTarget)} close to target`,
    },
    counts.onTarget > 0 && {
      key: 'on',
      tone: 'good',
      text: `${formatNumber(counts.onTarget)} on target`,
    },
  ].filter((chip): chip is { key: string; tone: string; text: string } => !!chip)
  const summary = monitoring?.summary
  const checked = monitoring?.lastCheckedAt
  return (
    <section className="landing-brief" aria-label="Where you stand" ref={stable.ref}>
      <div className="landing-brief__line">
        <FactLine facts={line} label="Where you stand" />
      </div>
      {(checked || summary) && (
        <p className="landing-brief__meta">
          {checked && (
            <span>
              Agnes checked your numbers <Timestamp value={checked} mode="relative" />
            </span>
          )}
          {summary && (
            <ButtonInline color="link" onClick={() => setReading(true)}>
              Read the brief
            </ButtonInline>
          )}
        </p>
      )}
      {summary && (
        <SidePanel
          open={reading}
          onOpenChange={(open) => !open && setReading(false)}
          title="Where you stand"
          lead={<AgentAvatar seed="agnes" kind="default" size={28} />}
          subtitle={
            checked ? (
              <>
                Agnes checked your numbers{' '}
                <Timestamp value={checked} mode="relative" focusable={false} />
              </>
            ) : undefined
          }
        >
          <div className="tw:flex tw:flex-col tw:gap-4 tw:pt-4">
            {chips.length > 0 && (
              <span className="landing-stand__chips" data-inline="">
                {chips.map((chip) => (
                  <span key={chip.key} className="landing-stand__chip" data-tone={chip.tone}>
                    {chip.text}
                  </span>
                ))}
              </span>
            )}
            <div className="landing-stand__summary">
              <ProseInline source={summary} />
            </div>
            <p className="landing-stand__meta tw:m-0">
              This is Agnes’s read of your numbers, not a verified figure.
            </p>
          </div>
        </SidePanel>
      )}
    </section>
  )
}
