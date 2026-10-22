import { Button, Skeleton } from '@keboola/design'
import {
  CalendarCheck,
  ChevronRight,
  Circle,
  CircleDot,
  Coffee,
  ListChecks,
} from '@keboola/design/icons'
import type { ReactNode } from 'react'
import {
  AppLink,
  LandingCard,
  LandingGroup,
  LandingList,
  LandingRunRow,
  ListRow,
  SectionEmpty,
  StatusMark,
  clock,
  toDate,
} from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { agentStatus } from '../agents-list/model'
import { McpIcon } from '../mcp-sources/McpIcon'
import { InboxMark } from '../notifications/InboxMark'
import {
  DAY_ROWS_SHOWN,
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
  MEETINGS_SHOWN,
  NEEDS_EMPTY,
  NEEDS_SHOWN,
  TASKS_EMPTY,
  TASKS_SHOWN,
  canJoin,
  needsYouMore,
  type NeedCounts,
  TODAY_EMPTY,
  TODAY_NOTHING_ON,
  dueLabel,
  upcomingItems,
  type EmptyCopy,
  type DayGroup,
  type DayItem,
  type DaySource,
  type TaskStatus,
} from './dayModel'

const AVATAR_STATE: Record<string, 'error' | 'attention' | 'working'> = {
  failed: 'error',
  'needs-you': 'attention',
  stuck: 'working',
}

const CONNECT_SUB: Record<'meeting' | 'task', string> = {
  meeting: 'See today’s meetings here.',
  task: 'See your open tasks here.',
}

const CONNECTIONS_HREF = '/plugins?view=connections'

const AGENT_RUNS: DayGroup = { kind: 'agent', source: AGNES_SOURCE, state: 'ready', items: [] }

const TASK_MARK: Record<TaskStatus, { icon: ReactNode; label: string }> = {
  todo: { icon: <Circle size={16} />, label: 'To do' },
  in_progress: { icon: <CircleDot size={16} />, label: 'In progress' },
  blocked: { icon: <StatusMark tone="failed" label="Blocked" bare />, label: 'Blocked' },
}

function Calm({ children }: { children: ReactNode }) {
  return <p className="tw:m-0 tw:py-1 tw:text-sm tw:text-muted-foreground">{children}</p>
}

function ActionButton({ action, name }: { action: DayAction; name: string }) {
  return (
    <span className="landing-day__action">
      <Button asChild variant="secondary" size="small">
        <AppLink href={action.href} aria-label={`${action.label}: ${name}`}>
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
  return <McpIcon slug={source.slug} name={source.name} hasIcon={source.hasIcon} size={32} />
}

function TimeColumn({ start, end, live }: { start: string; end?: string; live?: boolean }) {
  const from = toDate(start)
  const to = toDate(end)
  return (
    <span className="landing-day__time" data-live={live ? '' : undefined}>
      <span>{from ? clock(from) : ''}</span>
      {to && <span className="landing-day__time-end">{clock(to)}</span>}
    </span>
  )
}

export function NeedItemRow({ item, now }: { item: DayItem; now: Date }) {
  if (item.kind === 'meeting') {
    const join = canJoin(item, now) ? item.join : undefined
    return (
      <ListRow
        size="large"
        href={item.action.href}
        mark={<TimeColumn start={item.start} end={item.end} live={!!join} />}
        title={item.title}
        sub={item.context}
        clamp={1}
        action={join ? <ActionButton action={join} name={item.title} /> : undefined}
      />
    )
  }
  if (item.kind === 'task') {
    const mark = TASK_MARK[item.status]
    return (
      <ListRow
        size="large"
        mark={
          <span className="landing-day__status" data-status={item.status} title={mark.label}>
            {mark.icon}
          </span>
        }
        title={item.title}
        sub={[dueLabel(item.due, now), item.project, item.context].filter(Boolean).join(' · ')}
        clamp={1}
        action={<ActionButton action={item.action} name={item.title} />}
      />
    )
  }
  if (item.kind === 'inbox' || item.kind === 'signal') {
    const mark =
      item.kind === 'inbox' ? (
        <InboxMark kind={item.item.kind} targetType={item.item.target_type} size={40} />
      ) : (
        <InboxMark kind="admin_queue" targetType={item.signal.key} size={40} />
      )
    return (
      <ListRow
        size="large"
        mark={mark}
        title={item.title}
        sub={item.context}
        clamp={1}
        action={<ActionButton action={item.action} name={item.title} />}
      />
    )
  }
  const mark = (
    <AgentAvatar
      seed={item.agent.id}
      size={40}
      kind={item.agent.is_default ? 'default' : 'named'}
      look={item.agent.avatar}
      state={AVATAR_STATE[agentStatus(item.agent).tone]}
    />
  )
  if (opensOnly(item.action))
    return (
      <ListRow
        size="large"
        href={item.action.href}
        mark={mark}
        title={item.title}
        sub={item.context}
        clamp={1}
        trailing={chevron}
      />
    )
  return (
    <ListRow
      size="large"
      mark={mark}
      title={item.title}
      sub={item.context}
      clamp={1}
      action={<ActionButton action={item.action} name={item.title} />}
    />
  )
}

function LoadingRows() {
  return (
    <div className="landing-day__loading" aria-busy="true" aria-label="Loading">
      {[0, 1].map((i) => (
        <div key={i} className="landing-day__skeleton">
          <Skeleton className="landing-day__skeleton-mark" />
          <Skeleton className="landing-day__skeleton-line" />
        </div>
      ))}
    </div>
  )
}

function Empty({ icon, copy }: { icon: ReactNode; copy: EmptyCopy }) {
  return (
    <SectionEmpty icon={icon} title={copy.title}>
      {copy.line}
    </SectionEmpty>
  )
}

function GroupBody({
  group,
  now,
  onRetry,
  shown = DAY_ROWS_SHOWN,
}: {
  group: DayGroup
  now: Date
  onRetry?: () => void
  shown?: number
}) {
  if (
    group.state === 'not-offered' ||
    group.state === 'not-connected' ||
    group.state === 'expired'
  ) {
    const expired = group.state === 'expired'
    const href =
      group.source.connectHref ?? (group.state === 'not-offered' ? CONNECTIONS_HREF : undefined)
    const sub = CONNECT_SUB[group.kind === 'meeting' ? 'meeting' : 'task']
    return (
      <ListRow
        size="large"
        mark={<SourceMark source={group.source} />}
        title={expired ? `Reconnect ${group.source.name}` : `Connect ${group.source.name}`}
        sub={expired ? `${group.source.name} ended the connection.` : sub}
        action={
          href ? (
            <ActionButton
              name={group.source.name}
              action={{ label: expired ? 'Reconnect' : 'Connect', href }}
            />
          ) : undefined
        }
      />
    )
  }
  if (group.state === 'loading') return <LoadingRows />
  if (group.state === 'error')
    return (
      <div className="tw:flex tw:items-center tw:gap-3">
        <Calm>{group.error ?? `${group.source.name} could not be loaded.`}</Calm>
        {onRetry && (
          <Button variant="secondary" size="small" onClick={onRetry}>
            Try again
          </Button>
        )}
      </div>
    )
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
  if (group.kind !== 'agent')
    return (
      <LandingList label={DAY_HEADING[group.kind]} shown={shown}>
        {group.items.map((item) => (
          <NeedItemRow key={item.id} item={item} now={now} />
        ))}
      </LandingList>
    )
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

export function NeedsYouCard({
  group,
  total,
  now = new Date(),
  onRetry,
}: {
  group: DayGroup & { counts?: NeedCounts; agentsFailed?: boolean }
  total?: number
  now?: Date
  onRetry?: () => void
}) {
  const count = group.state === 'ready' ? (total ?? group.items.length) : 0
  const shown = group.state === 'ready' ? group.items : []
  const more = group.counts ? needsYouMore(group.counts, shown) : []
  return (
    <LandingCard id={NEEDS_ID} title="Needs you" count={count || undefined}>
      {group.agentsFailed && (
        <div className="tw:flex tw:items-center tw:gap-3">
          <Calm>Your agents could not be loaded.</Calm>
          {onRetry && (
            <Button variant="secondary" size="small" onClick={onRetry}>
              Try again
            </Button>
          )}
        </div>
      )}
      {group.state === 'ready' && shown.length === 0 && group.agentsFailed ? null : group.state ===
          'ready' && shown.length === 0 ? (
        <Empty icon={<Coffee />} copy={NEEDS_EMPTY} />
      ) : group.state === 'ready' ? (
        <>
          <LandingList label="Needs you" shown={NEEDS_SHOWN}>
            {shown.map((item) => (
              <NeedItemRow key={item.id} item={item} now={now} />
            ))}
          </LandingList>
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
}: {
  runs: TodayRun[] | undefined | null
  showRuns?: boolean
  groups: DayGroup[]
  now?: Date
  onRetry?: () => void
}) {
  const runsShown = showRuns && (runs === undefined || runs === null || runs.length > 0)
  const shownGroups = groups
    .map((group) =>
      group.state === 'ready' ? { ...group, items: upcomingItems(group.items, now) } : group,
    )
    .filter((group) => group.state !== 'ready' || group.items.length > 0)
  const empty = !runsShown && shownGroups.length === 0
  return (
    <LandingCard
      id={TODAY_ID}
      title="Today"
      link={showRuns ? { label: 'All reports', href: '/agents?view=scheduled' } : undefined}
    >
      {empty ? (
        <Empty
          icon={<CalendarCheck />}
          copy={!showRuns && groups.length === 0 ? TODAY_NOTHING_ON : TODAY_EMPTY}
        />
      ) : (
        <div className="landing-day">
          {runsShown && (
            <LandingGroup title="Agent runs">
              {runs === undefined ? (
                <LoadingRows />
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
              <GroupBody group={group} now={now} shown={MEETINGS_SHOWN} />
            </LandingGroup>
          ))}
        </div>
      )}
    </LandingCard>
  )
}

export function TasksCard({ group, now = new Date() }: { group: DayGroup; now?: Date }) {
  const ready = group.state === 'ready'
  return (
    <LandingCard
      id={TASKS_ID}
      title="Tasks"
      count={ready ? group.items.length || undefined : undefined}
    >
      {ready && group.items.length === 0 ? (
        <Empty icon={<ListChecks />} copy={TASKS_EMPTY} />
      ) : (
        <GroupBody group={group} now={now} shown={TASKS_SHOWN} />
      )}
    </LandingCard>
  )
}
