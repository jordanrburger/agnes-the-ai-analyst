import { ButtonInline } from '@keboola/design'
import { Fragment, useState } from 'react'
import { AppLink } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { LandingList, LandingSection } from '../../patterns/LandingPage'
import { SectionFailed } from '../../patterns/SectionEmpty'
import { SidePanel } from '../../patterns/SidePanel'
import { upcomingItems, type DayGroup, type DayItem } from './dayModel'
import { LoadingRows, NeedItemRow } from './YourDay'
import { useMonitoringHome } from './MonitoringHome'

export const UP_NEXT_SHOWN = 8
export const UP_NEXT_ID = 'home-up-next'

export type UpNextLane = 'numbers' | 'meetings' | 'decisions' | 'waiting' | 'agents' | 'tasks'

export const LANE_LABEL: Record<UpNextLane, string> = {
  numbers: 'Numbers',
  meetings: 'Meetings today',
  decisions: 'Decisions',
  waiting: 'Waiting on you',
  agents: 'Agents',
  tasks: 'Tasks',
}

const LANES = Object.keys(LANE_LABEL) as UpNextLane[]

const TITLE_PREFIX = /^(a decision is needed|confirm a decision recorded in your name)\s*:\s*/i

export const plainTitle = (title: string) => {
  const stripped = title.replace(TITLE_PREFIX, '')
  return stripped.charAt(0).toUpperCase() + stripped.slice(1)
}

function laneOf(item: DayItem): UpNextLane {
  if (item.kind === 'meeting') return 'meetings'
  if (item.kind === 'task') return 'tasks'
  if (item.kind === 'agent') return 'agents'
  if (item.kind === 'inbox' && item.item.kind === 'monitoring_finding') return 'numbers'
  if (item.kind === 'inbox' && item.item.kind.startsWith('decision_')) return 'decisions'
  return 'waiting'
}

export interface UpNextRow {
  item: DayItem
  lane: UpNextLane
}

export const isWorkspaceItem = (item: DayItem) =>
  item.kind === 'signal' || (item.kind === 'inbox' && item.item.kind === 'admin_queue')

const ready = (group: DayGroup | undefined) => (group?.state === 'ready' ? group.items : [])

export function upNextRows({
  needs,
  meetings,
  tasks,
  now,
}: {
  needs: DayGroup
  meetings?: DayGroup
  tasks?: DayGroup
  now: Date
}): { rows: UpNextRow[]; workspace: DayItem[] } {
  const all = [
    ...ready(needs).filter((item) => !isWorkspaceItem(item)),
    ...upcomingItems(ready(meetings), now),
    ...ready(tasks),
  ].map((item) => ({ item, lane: laneOf(item) }))
  return {
    rows: LANES.flatMap((lane) => all.filter((row) => row.lane === lane)),
    workspace: ready(needs).filter(isWorkspaceItem),
  }
}

const UPKEEP: Record<string, (n: number) => string> = {
  store_submissions: (n) => `${pluralize(n, 'store submission')} to review`,
  agent_share_requests: (n) => `${pluralize(n, 'agent share request')} to answer`,
}

export function upkeepLinks(items: DayItem[]): { key: string; label: string; href: string }[] {
  const kindOf = (item: DayItem) =>
    item.kind === 'inbox' && item.item.kind === 'admin_queue'
      ? (item.item.target_type ?? undefined)
      : undefined
  const sizes = new Map<string, number>()
  items.forEach((item) => {
    const kind = kindOf(item)
    if (kind && UPKEEP[kind]) sizes.set(kind, (sizes.get(kind) ?? 0) + 1)
  })
  const seen = new Set<string>()
  return items.flatMap((item) => {
    const kind = kindOf(item)
    const grouped = kind && UPKEEP[kind] && (sizes.get(kind) ?? 0) > 1
    if (!grouped) return [{ key: item.id, label: item.title, href: item.action.href }]
    if (seen.has(kind)) return []
    seen.add(kind)
    const label = UPKEEP[kind]
    return label ? [{ key: kind, label: label(sizes.get(kind)!), href: item.action.href }] : []
  })
}

function Rows({ rows, now, label }: { rows: UpNextRow[]; now: Date; label: string }) {
  const groups = LANES.flatMap((lane) => {
    const members = rows.filter((row) => row.lane === lane)
    return members.length ? [{ lane, members }] : []
  })
  return (
    <div className="up-next">
      {groups.map(({ lane, members }) => (
        <div key={lane} className="up-next__group">
          <p className="up-next__label">
            {LANE_LABEL[lane]}
            <span className="up-next__count">{members.length}</span>
          </p>
          <LandingList label={`${label}: ${LANE_LABEL[lane]}`} actions="hover">
            {members.map(({ item }) => (
              <NeedItemRow key={item.id} item={item} now={now} opensRow dense />
            ))}
          </LandingList>
        </div>
      ))}
    </div>
  )
}

export function UpNext({
  needs,
  meetings,
  tasks,
  now,
  onRetryNeeds,
  onRetryMeetings,
  onRetryTasks,
}: {
  needs: DayGroup & { agentsFailed?: boolean }
  meetings?: DayGroup
  tasks?: DayGroup
  now: Date
  onRetryNeeds?: () => void
  onRetryMeetings?: () => void
  onRetryTasks?: () => void
}) {
  const [all, setAll] = useState(false)
  const monitoring = useMonitoringHome()
  const { rows: raw, workspace } = upNextRows({ needs, meetings, tasks, now })
  const rows = raw
    .map((row) => {
      const { item } = row
      if (item.kind !== 'inbox' || item.item.kind !== 'monitoring_finding' || !item.item.target_id)
        return row
      const found = monitoring?.describeFinding(item.item.target_id)
      return found
        ? {
            ...row,
            item: { ...item, title: `${found.name} needs attention`, context: found.headline },
          }
        : row
    })
    .map((row) => ({ ...row, item: { ...row.item, title: plainTitle(row.item.title) } }))
  const pending =
    needs.state === 'loading' || tasks?.state === 'loading' || meetings?.state === 'loading'
  const failed = needs.state === 'error' || meetings?.state === 'error' || tasks?.state === 'error'
  const upkeep = upkeepLinks(workspace)
  return (
    <LandingSection
      id={UP_NEXT_ID}
      title="Up next"
      aside={
        <AppLink href="/inbox" className="landing-card__link">
          Inbox
        </AppLink>
      }
    >
      {needs.state === 'error' && (
        <SectionFailed title="What needs you couldn’t be loaded" onRetry={onRetryNeeds} />
      )}
      {needs.agentsFailed && (
        <SectionFailed title="Your agents couldn’t be loaded" onRetry={onRetryNeeds} />
      )}
      {meetings?.state === 'error' && (
        <SectionFailed title="Your meetings couldn’t be loaded" onRetry={onRetryMeetings} />
      )}
      {tasks?.state === 'error' && (
        <SectionFailed title="Your tasks couldn’t be loaded" onRetry={onRetryTasks} />
      )}
      {pending ? (
        <LoadingRows count={5} />
      ) : rows.length > 0 ? (
        <>
          <Rows rows={rows.slice(0, UP_NEXT_SHOWN)} now={now} label="Up next" />
          {rows.length > UP_NEXT_SHOWN && (
            <ButtonInline
              color="link"
              className="up-next-more tw:self-start"
              onClick={() => setAll(true)}
            >
              See all {rows.length}
            </ButtonInline>
          )}
        </>
      ) : failed ? null : (
        <p className="landing-quiet tw:m-0">You’re clear. Nothing needs you right now.</p>
      )}
      {upkeep.length > 0 && (
        <p className="landing-quiet tw:m-0">
          <span>Workspace</span>
          {upkeep.map((link) => (
            <Fragment key={link.key}>
              {' · '}
              <AppLink href={link.href}>{link.label}</AppLink>
            </Fragment>
          ))}
        </p>
      )}
      <SidePanel
        open={all}
        onOpenChange={setAll}
        title="Up next"
        subtitle={pluralize(rows.length, 'thing')}
      >
        <Rows rows={rows} now={now} label="Everything up next" />
      </SidePanel>
    </LandingSection>
  )
}
