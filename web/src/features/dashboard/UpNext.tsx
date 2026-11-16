import { ButtonInline } from '@keboola/design'
import { Fragment, useState } from 'react'
import { AppLink, StateView } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { LandingList, LandingSection } from '../../patterns/LandingPage'
import { SectionFailed } from '../../patterns/SectionEmpty'
import { Segmented } from '../../patterns/Segmented'
import { SidePanel } from '../../patterns/SidePanel'
import { upcomingItems, type DayGroup, type DayItem } from './dayModel'
import { NeedItemRow } from './YourDay'
import { useMonitoringHome } from './MonitoringHome'

export const UP_NEXT_SHOWN = 8
export const UP_NEXT_ID = 'home-up-next'

export type UpNextLane = 'needs' | 'meetings' | 'tasks'
type Filter = 'all' | UpNextLane

export interface UpNextRow {
  item: DayItem
  lane: UpNextLane
}

const LANE_LABEL: Record<UpNextLane, string> = {
  needs: 'Needs you',
  meetings: 'Meetings',
  tasks: 'Tasks',
}

export const isWorkspaceItem = (item: DayItem) =>
  item.kind === 'signal' || (item.kind === 'inbox' && item.item.kind === 'admin_queue')

const isFinding = (item: DayItem) =>
  item.kind === 'inbox' && item.item.kind === 'monitoring_finding'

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
  const own = ready(needs).filter((item) => !isWorkspaceItem(item))
  const lane =
    (name: UpNextLane) =>
    (item: DayItem): UpNextRow => ({ item, lane: name })
  return {
    rows: [
      ...own.filter(isFinding).map(lane('needs')),
      ...upcomingItems(ready(meetings), now).map(lane('meetings')),
      ...own.filter((item) => !isFinding(item)).map(lane('needs')),
      ...ready(tasks).map(lane('tasks')),
    ],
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
  return (
    <LandingList label={label} actions="hover">
      {rows.map(({ item }, index) => (
        <NeedItemRow key={item.id} item={item} now={now} opensRow next={index === 0} lines={2} />
      ))}
    </LandingList>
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
  const [filter, setFilter] = useState<Filter>('all')
  const [all, setAll] = useState(false)
  const monitoring = useMonitoringHome()
  const { rows: raw, workspace } = upNextRows({ needs, meetings, tasks, now })
  const rows = raw.map((row) => {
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
  const counts = rows.reduce<Record<UpNextLane, number>>(
    (sum, row) => ({ ...sum, [row.lane]: sum[row.lane] + 1 }),
    { needs: 0, meetings: 0, tasks: 0 },
  )
  const lanes = (Object.keys(LANE_LABEL) as UpNextLane[]).filter((lane) => counts[lane] > 0)
  const chosen = filter === 'all' || counts[filter] > 0 ? filter : 'all'
  const shown = chosen === 'all' ? rows : rows.filter((row) => row.lane === chosen)
  const loading = needs.state === 'loading' && rows.length === 0
  const upkeep = upkeepLinks(workspace)
  return (
    <LandingSection id={UP_NEXT_ID} title="Up next" aside={<AppLink href="/inbox">Inbox</AppLink>}>
      {lanes.length > 1 && (
        <Segmented
          type="single"
          size="small"
          aria-label="Show in Up next"
          value={chosen}
          onValueChange={(value) => {
            if (value) setFilter(value as Filter)
          }}
        >
          <Segmented.Item value="all">All {rows.length}</Segmented.Item>
          {lanes.map((lane) => (
            <Segmented.Item key={lane} value={lane}>
              {LANE_LABEL[lane]} {counts[lane]}
            </Segmented.Item>
          ))}
        </Segmented>
      )}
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
      {loading ? (
        <StateView state="loading" message="Checking what needs you" />
      ) : shown.length === 0 && needs.state === 'ready' ? (
        <StateView state="empty" message="You’re clear. Nothing needs you right now." />
      ) : (
        <>
          <Rows rows={shown.slice(0, UP_NEXT_SHOWN)} now={now} label="Up next" />
          {shown.length > UP_NEXT_SHOWN && (
            <ButtonInline color="link" className="tw:self-start" onClick={() => setAll(true)}>
              See all {shown.length}
            </ButtonInline>
          )}
        </>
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
        subtitle={`${shown.length} things`}
      >
        <Rows rows={shown} now={now} label="Everything up next" />
      </SidePanel>
    </LandingSection>
  )
}
