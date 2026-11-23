import { Button } from '@keboola/design'
import { useState } from 'react'
import { AppLink } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { pluralWord } from '../../patterns/pluralize'
import { formatTimestamp } from '../../patterns/timeFormat'
import {
  WeekTimeline,
  WeekTimelinePicked,
  type WeekTimelineMark,
} from '../../patterns/WeekTimeline'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentIndexRow } from '../agents-list/model'
import {
  firstPick,
  weekLanes,
  weekShare,
  weekStart,
  weekTally,
  type WeekDot,
  type WeekLane,
} from './week'

const MARK_WORD: Record<WeekTimelineMark, string> = {
  done: 'Finished',
  report: 'Reported findings',
  needs: 'Stopped',
  running: 'Running now',
  next: 'Scheduled',
}

const OPEN_WORD: Record<WeekTimelineMark, string> = {
  done: 'See run',
  report: 'Read report',
  needs: 'See what happened',
  running: 'Watch',
  next: 'See agent',
}

const when = (at: Date) => formatTimestamp(at, { mode: 'absolute' })

function Avatar({ lane, size }: { lane: WeekLane; size: number }) {
  return (
    <AgentAvatar
      seed={lane.agentId}
      size={size}
      kind={lane.agent?.is_default ? 'default' : 'named'}
      look={lane.agent?.avatar}
    />
  )
}

export function WeekOfWork({
  dots,
  agents,
  schedules,
  now,
  start,
  lastWeek = false,
  truncated = false,
}: {
  start?: Date
  lastWeek?: boolean
  truncated?: boolean
  dots: WeekDot[]
  agents: AgentIndexRow[] | null | undefined
  schedules: ScheduleRow[] | null | undefined
  now: Date
}) {
  const lanes = weekLanes(dots, agents, schedules)
  const shown = lanes.flatMap((lane) => lane.dots)
  const [pickedKey, setPickedKey] = useState<string | null>(null)
  const picked = shown.find((dot) => dot.key === pickedKey) ?? firstPick(shown)
  if (lanes.length === 0) return null
  const from = start ?? weekStart(now)
  const period = lastWeek ? 'last week' : 'this week'
  const tally = weekTally(dots)
  const pickedLane = picked && lanes.find((lane) => lane.agentId === picked.agentId)
  const facts = [
    {
      key: 'runs',
      count: tally.runs,
      label:
        pluralWord(tally.runs, 'run', 'runs') +
        (truncated ? `, the latest ${period}` : ` ${period}`),
    },
    { key: 'reports', count: tally.reports, label: pluralWord(tally.reports, 'report', 'reports') },
    {
      key: 'needs',
      count: tally.needs,
      label: pluralWord(tally.needs, 'run stopped', 'runs stopped'),
      alert: true,
    },
  ].filter((fact) => fact.key === 'runs' || fact.count > 0)
  return (
    <WeekTimeline
      label={lastWeek ? 'Last week, your agents' : 'This week, your agents'}
      facts={facts}
      legend={(['done', 'report', 'needs', 'running', 'next'] as const).map((mark) => ({
        mark,
        label: MARK_WORD[mark],
      }))}
      today={lastWeek ? undefined : (now.getDay() + 6) % 7}
      now={lastWeek ? undefined : weekShare(now, from)}
      picked={picked?.key}
      announce={pickedKey !== null}
      onPick={setPickedKey}
      lanes={lanes.map((lane) => ({
        key: lane.agentId,
        name: lane.name,
        avatar: <Avatar lane={lane} size={22} />,
        dots: lane.dots.map((dot) => ({
          key: dot.key,
          share: weekShare(dot.at, from),
          mark: dot.mark,
          label: `${lane.name}, ${when(dot.at)}, ${MARK_WORD[dot.mark]}: ${dot.title}`,
          hint: `${MARK_WORD[dot.mark]} · ${when(dot.at)} · ${dot.title}`,
        })),
      }))}
      footer={
        picked &&
        pickedLane && (
          <WeekTimelinePicked
            avatar={<Avatar lane={pickedLane} size={28} />}
            title={picked.title}
            meta={`${pickedLane.name} · ${when(picked.at)} · ${MARK_WORD[picked.mark]}`}
            action={
              <Button asChild variant="secondary" size="small">
                <AppLink href={picked.href ?? `/agents?open=${encodeURIComponent(picked.agentId)}`}>
                  {OPEN_WORD[picked.mark]}
                </AppLink>
              </Button>
            }
          />
        )
      }
    />
  )
}
