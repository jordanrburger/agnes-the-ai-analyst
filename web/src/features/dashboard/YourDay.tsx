import { Button } from '@keboola/design'
import { ChevronRight, Sparkles } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { AppLink, ListRow, clock, toDate } from '../../patterns'
import { ConnectTile } from '../../patterns/ConnectTile'
import {
  LandingCard,
  LandingGroup,
  LandingList,
  LandingRunRow,
  LandingSkeletonRows,
} from '../../patterns/LandingPage'
import { SectionFailed } from '../../patterns/SectionEmpty'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { askInChat } from '../../patterns/askHandoff'
import { agentStatus } from '../agents-list/model'
import { McpIcon } from '../mcp-sources/McpIcon'
import { connectionsHref, usePluginsDestination } from '../library-classic/switch'
import { InboxMark } from '../notifications/InboxMark'
import {
  DAY_ROWS_SHOWN,
  briefLabel,
  NEEDS_ID,
  TASKS_ID,
  TODAY_ID,
  type DayAction,
  type TodayRun,
} from './model'
import {
  AGNES_SOURCE,
  DAY_EMPTY,
  DAY_HEADING,
  NEEDS_EMPTY,
  NEEDS_SHOWN,
  isUpkeep,
  canJoin,
  isExternal,
  needsYouMore,
  type NeedCounts,
  TODAY_EMPTY,
  TODAY_NOTHING_ON,
  dayItemText,
  dueLabel,
  upcomingItems,
  type DayGroup,
  type DayItem,
  type DaySource,
} from './dayModel'
import { canPrepare, meetingFact, nextToPrepare, taskFact } from './rowFacts'
import { useOpenDayItem } from './DayPanelProvider'
import { useMonitoringHome } from './MonitoringHome'
import { FactBadge } from './FactBadge'
import { IssueStage } from './IssueStage'
import { PRIORITY_WORD, STAGE_WORD, stageWord, taskSections, type Task } from './tasks'
import { inboxKind, needsYouTrack } from './homeEvents'

const AVATAR_STATE: Record<string, 'error' | 'attention' | 'working'> = {
  failed: 'error',
  'needs-you': 'attention',
  stuck: 'working',
}

const CONNECT_VALUE: Record<'meeting' | 'task', string> = {
  meeting: 'Connect your calendar so your agents can use it',
  task: 'Connect Linear so your agents can use it',
}

const CONNECTED: Record<'meeting' | 'task', { line: string; ask: string; question: string }> = {
  meeting: {
    line: 'Home can’t list meetings from this connection. Chat can still read your calendar.',
    ask: 'Ask about today’s meetings',
    question: 'What’s on my calendar today? List my meetings with times and who’s attending.',
  },
  task: {
    line: 'Home can’t list issues from this connection. Chat can still read Linear.',
    ask: 'Ask about my open issues',
    question: 'Which Linear issues are assigned to me right now, and which should I do first?',
  },
}

const AGENT_RUNS: DayGroup = { kind: 'agent', source: AGNES_SOURCE, state: 'ready', items: [] }

export function helpQuestion(task: Task): string {
  return `Help me with ${task.key ? `${task.key}: ` : ''}${task.title}`
}

function HelpButton({ task }: { task: Task }) {
  return (
    <span className="landing-day__action landing-day__prepare" data-later>
      <Button
        variant="secondary"
        size="small"
        aria-label={`Help me with ${task.title}`}
        onClick={() => void askInChat(helpQuestion(task), [], task.about)}
      >
        <Sparkles size={14} aria-hidden />
        <span className="landing-day__prepare-label">Help me</span>
      </Button>
    </span>
  )
}

function PrepareButton({
  item,
  later,
}: {
  item: Extract<DayItem, { kind: 'meeting' }>
  later: boolean
}) {
  const openDay = useOpenDayItem()
  return (
    <span className="landing-day__action landing-day__prepare" data-later={later || undefined}>
      <Button
        variant="secondary"
        size="small"
        aria-label={`Prepare for ${item.title}`}
        onClick={() =>
          openDay ? openDay(item, true) : void askInChat(briefLabel(item.title), [], item.about)
        }
      >
        <Sparkles size={14} aria-hidden />
        <span className="landing-day__prepare-label">Prepare</span>
      </Button>
    </span>
  )
}

function Calm({ children }: { children: ReactNode }) {
  return <p className="tw:m-0 tw:py-1 tw:text-sm tw:text-muted-foreground">{children}</p>
}

function ActionButton({
  action,
  name,
  track,
}: {
  action: DayAction
  name: string
  track?: ReturnType<typeof needsYouTrack> | Record<string, never>
}) {
  return (
    <span className="landing-day__action" {...track}>
      <Button asChild variant="secondary" size="small">
        <AppLink
          href={action.href}
          aria-label={`${action.label}: ${name}`}
          external={isExternal(action.href)}
        >
          {action.label}
        </AppLink>
      </Button>
    </span>
  )
}

const opensOnly = (action: DayAction) => action.label === 'Open'

const chevron = (
  <span className="landing-day__chevron" aria-hidden="true">
    <ChevronRight size={16} />
  </span>
)

function SourceMark({ source }: { source: DaySource }) {
  return <McpIcon slug={source.slug} name={source.name} hasIcon={source.hasIcon} size={40} />
}

function TimeColumn({
  start,
  end,
  live,
  allDay,
}: {
  start: string
  end?: string
  live?: boolean
  allDay?: boolean
}) {
  const from = toDate(start)
  const to = toDate(end)
  if (allDay)
    return (
      <span className="landing-day__time">
        <span>All day</span>
      </span>
    )
  return (
    <span className="landing-day__time" data-live={live ? '' : undefined}>
      <span>{from ? clock(from) : ''}</span>
      {to && <span className="landing-day__time-end">{clock(to)}</span>}
    </span>
  )
}

export function NeedItemRow({
  item,
  now,
  opensRow = false,
  next = false,
  lines = 1,
  dense = false,
  kind,
  reveal = false,
  ask,
  needsYou = false,
}: {
  item: DayItem
  now: Date
  opensRow?: boolean
  next?: boolean
  lines?: 1 | 2
  dense?: boolean
  kind?: string
  reveal?: boolean
  ask?: { byline: ReactNode; title?: string; note?: ReactNode }
  needsYou?: boolean
}) {
  const revealed = reveal && !ask ? ('hover' as const) : undefined
  const asked = ask
    ? {
        byline: ask.byline,
        title: ask.title ?? item.title,
        note: ask.note,
        sub: undefined,
        meta: undefined,
        actionReveal: undefined,
      }
    : {}
  const withKind = (sub: ReactNode) =>
    kind ? (
      <>
        <span className="landing-day__kind">{kind}</span>
        {sub ? <> · {sub}</> : null}
      </>
    ) : (
      sub
    )
  const markSize = dense ? 28 : 40
  const rowSize = dense ? undefined : ('large' as const)
  const openDay = useOpenDayItem()
  const track = needsYou
    ? needsYouTrack(item.kind === 'inbox' ? inboxKind(item.item.kind) : item.kind)
    : {}
  const target =
    openDay && (item.kind === 'meeting' || item.kind === 'task')
      ? { onClick: () => openDay(item), 'aria-haspopup': 'dialog' as const }
      : { href: item.action.href, newTab: isExternal(item.action.href) }
  if (item.kind === 'meeting') {
    const join = canJoin(item, now) ? item.join : undefined
    const prepare = canPrepare(item, now)
    const fact = meetingFact(item, now)
    return (
      <ListRow
        {...track}
        size={rowSize}
        {...target}
        mark={<TimeColumn start={item.start} end={item.end} live={!!join} allDay={item.allDay} />}
        title={item.title}
        sub={withKind(item.context)}
        clamp={lines}
        meta={fact ? <FactBadge fact={fact} /> : undefined}
        action={
          join || prepare ? (
            <span className="landing-day__actions">
              {join && <ActionButton action={join} name={item.title} />}
              {prepare && <PrepareButton item={item} later={!next && !join} />}
            </span>
          ) : undefined
        }
        actionReveal={next || join ? undefined : 'hover'}
      />
    )
  }
  if (item.kind === 'task') {
    const fact = taskFact(item, now)
    const due = fact?.due ? null : dueLabel(item.due, now)
    const word = stageWord(item)
    const priority = item.priority ? PRIORITY_WORD[item.priority] : undefined
    const sub = [
      item.stage !== 'blocked' && word,
      priority && `${priority} priority`,
      due,
      item.key,
    ]
    return (
      <ListRow
        {...track}
        size={rowSize}
        mark={
          dense || lines === 2 ? (
            <span className="landing-day__mark-box">
              <IssueStage stage={item.stage} label={STAGE_WORD[item.stage]} />
            </span>
          ) : (
            <IssueStage stage={item.stage} label={STAGE_WORD[item.stage]} />
          )
        }
        title={item.title}
        sub={withKind(sub.filter(Boolean).join(' · '))}
        clamp={lines}
        meta={fact ? <FactBadge fact={fact} /> : undefined}
        {...target}
        action={item.stage === 'in_review' ? undefined : <HelpButton task={item} />}
        actionReveal="hover"
        trailing={item.stage === 'in_review' ? chevron : undefined}
        {...asked}
      />
    )
  }
  if (item.kind === 'inbox' || item.kind === 'signal') {
    const mark =
      item.kind === 'inbox' ? (
        <InboxMark kind={item.item.kind} targetType={item.item.target_type} size={markSize} />
      ) : (
        <InboxMark kind="admin_queue" targetType={item.signal.key} size={markSize} />
      )
    const action = <ActionButton action={item.action} name={item.title} track={track} />
    return opensRow ? (
      <ListRow
        {...track}
        size={rowSize}
        href={item.action.href}
        mark={mark}
        title={item.title}
        sub={withKind(item.context)}
        clamp={lines}
        action={action}
        actionReveal={revealed}
        {...asked}
      />
    ) : (
      <ListRow
        {...track}
        size={rowSize}
        mark={mark}
        title={item.title}
        sub={withKind(item.context)}
        clamp={lines}
        action={action}
        actionReveal={revealed}
        {...asked}
      />
    )
  }
  const mark = (
    <AgentAvatar
      seed={item.agent.id}
      size={markSize}
      kind={item.agent.is_default ? 'default' : 'named'}
      look={item.agent.avatar}
      state={AVATAR_STATE[agentStatus(item.agent).tone]}
    />
  )
  if (opensOnly(item.action))
    return (
      <ListRow
        {...track}
        size={rowSize}
        href={item.action.href}
        mark={mark}
        title={item.title}
        sub={withKind(item.context)}
        clamp={lines}
        trailing={chevron}
        {...asked}
      />
    )
  const action = <ActionButton action={item.action} name={item.title} track={track} />
  return opensRow ? (
    <ListRow
      {...track}
      size={rowSize}
      href={item.action.href}
      mark={mark}
      title={item.title}
      sub={withKind(item.context)}
      clamp={lines}
      action={action}
      actionReveal={revealed}
      {...asked}
    />
  ) : (
    <ListRow
      {...track}
      size={rowSize}
      mark={mark}
      title={item.title}
      sub={withKind(item.context)}
      clamp={lines}
      action={action}
      actionReveal={revealed}
      {...asked}
    />
  )
}

export function ConnectGroupTile({ group }: { group: DayGroup }) {
  const pluginsOn = usePluginsDestination()
  const href =
    group.source.connectHref ??
    (group.state === 'not-offered' ? connectionsHref(pluginsOn) : undefined)
  return (
    <ConnectTile
      logo={<SourceMark source={group.source} />}
      name={group.source.name}
      value={CONNECT_VALUE[group.kind === 'meeting' ? 'meeting' : 'task']}
      href={href}
      expired={group.state === 'expired'}
    />
  )
}

export function ConnectedSoon({ group }: { group: DayGroup }) {
  const copy = CONNECTED[group.kind === 'meeting' ? 'meeting' : 'task']
  return (
    <div className="landing-day__connected">
      <SourceMark source={group.source} />
      <div className="landing-day__connected-text">
        <p className="landing-day__connected-title">{group.source.name} is connected</p>
        <p className="landing-day__connected-line">{copy.line}</p>
        <div className="landing-day__connected-actions">
          <Button variant="secondary" size="small" onClick={() => void askInChat(copy.question)}>
            <Sparkles size={14} aria-hidden />
            {copy.ask}
          </Button>
          {group.source.connectHref && (
            <AppLink href={group.source.connectHref} className="landing-card__link">
              Manage connection
            </AppLink>
          )}
        </div>
      </div>
    </div>
  )
}

function GroupBody({ group, now, onRetry }: { group: DayGroup; now: Date; onRetry?: () => void }) {
  if (group.state === 'not-offered' || group.state === 'not-connected' || group.state === 'expired')
    return <ConnectGroupTile group={group} />
  if (group.state === 'loading') return <LandingSkeletonRows rows={2} />
  if (group.state === 'error')
    return (
      <SectionFailed
        title={group.error ?? `${group.source.name} could not be loaded.`}
        onRetry={onRetry}
      />
    )
  if (group.unreadable) return <ConnectedSoon group={group} />
  if (group.items.length === 0)
    return group.kind === 'agent' ? (
      <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
        <Calm>{DAY_EMPTY.agent}</Calm>
        <AppLink href="/agents" className="landing-card__more">
          See your agents
        </AppLink>
      </div>
    ) : (
      <Calm>{DAY_EMPTY[group.kind]}</Calm>
    )
  if (group.kind !== 'agent') {
    const next = nextToPrepare(group.items, now)
    return (
      <LandingList
        label={DAY_HEADING[group.kind]}
        items={group.items}
        itemKey={(item) => item.id}
        search={{ text: dayItemText, noun: { one: 'item', other: 'items' } }}
      >
        {(item) => <NeedItemRow item={item} now={now} next={item.id === next} />}
      </LandingList>
    )
  }
  return (
    <>
      {group.items.slice(0, DAY_ROWS_SHOWN).map((item) => (
        <NeedItemRow key={item.id} item={item} now={now} />
      ))}
      {group.items.length > DAY_ROWS_SHOWN && (
        <AppLink href="/agents" className="landing-card__more">
          {group.items.length - DAY_ROWS_SHOWN} more on Agents
        </AppLink>
      )}
    </>
  )
}

function named(item: DayItem, monitoring: ReturnType<typeof useMonitoringHome>): DayItem {
  if (item.kind !== 'inbox' || item.item.target_type !== 'monitoring_finding') return item
  const found = item.item.target_id ? monitoring?.describeFinding(item.item.target_id) : undefined
  return found
    ? { ...item, title: found.name, context: `Needs attention · ${found.headline}` }
    : item
}

export function NeedsYouCard({
  group,
  total,
  now = new Date(),
  onRetry,
}: {
  group: DayGroup & {
    counts?: NeedCounts
    agentsFailed?: boolean
    inboxTotal?: number
    fixing?: number
  }
  total?: number
  now?: Date
  onRetry?: () => void
}) {
  const monitoring = useMonitoringHome()
  const mine = group.state === 'ready' ? group.items.filter((item) => !isUpkeep(item)) : []
  const count = group.state === 'ready' ? (total ?? mine.length) : 0
  const shown = mine.map((item) => named(item, monitoring))
  const more = group.counts ? needsYouMore(group.counts, shown, group.inboxTotal) : []
  const upkeep =
    group.state === 'ready' && ((group.counts?.signal ?? 0) > 0 || (group.fixing ?? 0) > 0)
  const calm = group.state === 'ready' && count === 0 && shown.length === 0 && !group.agentsFailed
  return (
    <LandingCard
      id={NEEDS_ID}
      title="Needs you"
      count={count || undefined}
      empty={calm ? NEEDS_EMPTY.title : undefined}
      link={upkeep ? { label: 'Needs fixing', href: '/inbox' } : undefined}
    >
      {group.agentsFailed && (
        <SectionFailed title="Your agents could not be loaded." onRetry={onRetry} />
      )}
      {group.state === 'ready' ? (
        <>
          {shown.length > 0 && (
            <LandingList
              label="Needs you"
              actions="hover"
              shown={NEEDS_SHOWN}
              items={shown}
              itemKey={(item) => item.id}
              search={{
                elsewhere:
                  'A summary card; the Inbox it links to searches everything that needs you.',
              }}
            >
              {(item) => <NeedItemRow item={item} now={now} opensRow needsYou />}
            </LandingList>
          )}
          {more.length > 0 && (
            <p className="landing-card__more-row">
              {more.map((link) => (
                <AppLink key={link.href} href={link.href} className="landing-card__more">
                  {link.label}
                </AppLink>
              ))}
            </p>
          )}
        </>
      ) : (
        <GroupBody group={group} now={now} onRetry={onRetry} />
      )}
    </LandingCard>
  )
}

export function TodayCard({
  runs,
  showRuns = true,
  groups,
  now = new Date(),
  onRetry,
  onRetryMeetings,
}: {
  runs: TodayRun[] | undefined | null
  showRuns?: boolean
  groups: DayGroup[]
  now?: Date
  onRetry?: () => void
  onRetryMeetings?: () => void
}) {
  const runsShown = showRuns && (runs === undefined || runs === null || runs.length > 0)
  const shownGroups = groups.map((group) =>
    group.state === 'ready' ? { ...group, items: upcomingItems(group.items, now) } : group,
  )
  const empty = !runsShown && shownGroups.length === 0
  const calendar = shownGroups.find((group) => group.kind === 'meeting' && group.more)?.more
  return (
    <LandingCard
      id={TODAY_ID}
      title="Today"
      link={calendar ? { label: 'Calendar', href: calendar } : undefined}
      empty={
        empty
          ? (!showRuns && groups.length === 0 ? TODAY_NOTHING_ON : TODAY_EMPTY).title
          : undefined
      }
    >
      {!empty && (
        <div className="landing-day">
          {runsShown && (
            <LandingGroup title="Agent runs">
              {runs === undefined ? (
                <LandingSkeletonRows rows={2} />
              ) : runs === null ? (
                <GroupBody
                  group={{
                    ...AGENT_RUNS,
                    state: 'error',
                    error: 'Your agents’ runs could not be loaded.',
                  }}
                  now={now}
                  onRetry={onRetry}
                />
              ) : (
                runs.map((run) => (
                  <LandingRunRow
                    key={run.key}
                    time={clock(new Date(run.at))}
                    title={run.title}
                    sub={run.state === 'failed' ? run.sub : undefined}
                    state={run.state}
                    href={run.href}
                  />
                ))
              )}
            </LandingGroup>
          )}
          {shownGroups.map((group) => (
            <LandingGroup key={`${group.kind}:${group.source.id}`} title={DAY_HEADING[group.kind]}>
              <GroupBody group={group} now={now} onRetry={onRetryMeetings} />
            </LandingGroup>
          ))}
        </div>
      )}
    </LandingCard>
  )
}

export function TasksCard({
  group,
  now = new Date(),
  onRetry,
}: {
  group: DayGroup
  now?: Date
  onRetry?: () => void
}) {
  const ready = group.state === 'ready'
  return (
    <LandingCard
      id={TASKS_ID}
      title="Tasks"
      link={group.more ? { label: 'All issues', href: group.more } : undefined}
      count={
        ready
          ? taskSections(group.items, now).find((s) => s.key === 'move')?.items.length
          : undefined
      }
    >
      <TasksBody group={group} now={now} onRetry={onRetry} />
    </LandingCard>
  )
}

function TasksBody({ group, now, onRetry }: { group: DayGroup; now: Date; onRetry?: () => void }) {
  if (group.state !== 'ready' || group.unreadable || group.items.length === 0)
    return (
      <>
        <GroupBody group={group} now={now} onRetry={onRetry} />
        <BacklogLink group={group} />
      </>
    )
  const sections = taskSections(group.items, now)
  return (
    <div className="landing-day landing-tasks">
      {sections[0]?.key !== 'move' && <Calm>Nothing is waiting on you right now.</Calm>}
      {sections.map((section) => (
        <LandingGroup
          key={section.key}
          title={
            section.key === 'move' ? section.title : `${section.title} · ${section.items.length}`
          }
        >
          <LandingList
            label={section.title}
            items={section.items}
            itemKey={(item) => item.id}
            search={{ text: dayItemText, noun: { one: 'item', other: 'items' } }}
          >
            {(item) => <NeedItemRow item={item} now={now} />}
          </LandingList>
        </LandingGroup>
      ))}
      <BacklogLink group={group} />
    </div>
  )
}

function BacklogLink({ group }: { group: DayGroup }) {
  if (group.state !== 'ready' || !group.backlog) return null
  const words = `${group.backlog} more in Backlog`
  return group.more ? (
    <AppLink href={group.more} external className="landing-card__more landing-day__later">
      {words}
    </AppLink>
  ) : (
    <p className="landing-card__more landing-day__later">{words}</p>
  )
}
