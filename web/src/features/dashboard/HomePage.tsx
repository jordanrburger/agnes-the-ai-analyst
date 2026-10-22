import { Button, ButtonInline } from '@keboola/design'
import type { ReactNode } from 'react'
import { useQuery, type UseQueryResult } from '@tanstack/react-query'
import {
  AppLink,
  BriefCard,
  FactLine,
  LandingArrange,
  LandingArtifacts,
  LandingCard,
  LandingEmpty,
  LandingSection,
  ListRow,
  Timestamp,
} from '../../patterns'
import { PINS_KEY, type HomeSummary, type homeDashboardApi } from './api'
import { authorizeHref } from '../my-connections/ConnectionCard'
import type { ConnectionSource } from '../my-connections/api'
import { toolHref } from '../my-connections/toolCard'
import { toast } from '../../patterns/toast'
import { movedOrder, urgentSections, useUrgentDay, type MovedUp } from './urgent'
import { NeedsYouCard, TasksCard, TodayCard } from './YourDay'
import { connectionGroup, type DayGroup } from './dayModel'
import { useNeedsYou } from './needsYouSource'
import { dayLine } from './dayLine'
import { useLivePins } from './livePins'
import { morningBrief } from './morningBrief'
import { useBriefVisit } from './briefVisit'
import type { ApiClient } from '../../api/client'
import {
  agentResults,
  newForYou,
  recentArtifacts,
  seesNoData,
  todayRuns,
  type DaySignals,
} from './model'
import { InboxMark } from '../notifications/InboxMark'
import { CustomizeLink, TodaySources } from './HomeCustomize'
import { Tiles } from './Tiles'
import {
  reordered,
  sectionChosen,
  sectionLabel,
  sectionOn,
  sectionOrder,
  sectionWidth,
  todayOn,
  toggled,
  widened,
  type HomeLayout,
  type HomeSection,
} from './homeLayout'

type Client = ReturnType<typeof homeDashboardApi>

const loaded = <T,>(query: UseQueryResult<T>): T | null | undefined =>
  query.isError ? null : query.data

export function useHomeSummary(api: ApiClient, client: Client, isAdmin = false) {
  const needs = useNeedsYou(api, isAdmin)
  const connections = useQuery({
    queryKey: ['home-dashboard', 'connections'],
    queryFn: client.connections,
  })
  const summary: HomeSummary = { ...needs.summary, connections: loaded(connections) }
  return {
    summary,
    needs: { group: needs.group, total: needs.total, failed: needs.failed },
    updatesUnread: needs.counts.data?.updates_unread,
    retryAgents: needs.retryAgents,
    retrySchedules: needs.retrySchedules,
  }
}

const connectHref = (source: ConnectionSource) =>
  source.auth_kind === 'oauth' && source.can_act
    ? authorizeHref(source.id, 'home')
    : toolHref(`source:${source.id}`)

export function dayGroups(summary: HomeSummary, layout: HomeLayout): DayGroup[] {
  return todayOn(layout, 'meeting')
    ? [connectionGroup('meeting', summary.connections, connectHref)]
    : []
}

export function tasksGroup(summary: HomeSummary): DayGroup {
  return connectionGroup('task', summary.connections, connectHref)
}

export function useNoData(client: Client, summary: HomeSummary): boolean {
  const pins = useQuery({ queryKey: PINS_KEY, queryFn: client.pins })
  const tables = useQuery({
    queryKey: ['home-dashboard', 'tables'],
    queryFn: client.tables,
    staleTime: 5 * 60_000,
  })
  return seesNoData({ summary, pins: pins.data?.pins, tables: tables.data })
}

export function daySignals(
  home: ReturnType<typeof useHomeSummary>,
  layout: HomeLayout,
): DaySignals {
  const meeting = dayGroups(home.summary, layout)[0]
  const tasks = tasksGroup(home.summary)
  return {
    meetings:
      meeting?.state === 'ready'
        ? meeting.items.flatMap((item) => (item.kind === 'meeting' ? [item] : []))
        : [],
    tasks:
      tasks.state === 'ready'
        ? tasks.items.flatMap((item) => (item.kind === 'task' ? [item] : []))
        : [],
    agents: home.summary.agents,
    needs: home.needs.group.items,
    pending:
      meeting?.state === 'loading' ||
      tasks.state === 'loading' ||
      home.summary.agents === undefined ||
      home.needs.group.state === 'loading',
  }
}

export function TodayLine({
  client,
  home,
  layout,
}: {
  client: Client
  home: ReturnType<typeof useHomeSummary>
  layout: HomeLayout
}) {
  const live = useLivePins(client)
  const needsGone = home.needs.failed && home.needs.total === undefined
  if ((home.needs.total === undefined && !needsGone) || !live.settled) return null
  const meeting = sectionOn(layout, 'today') ? dayGroups(home.summary, layout)[0] : undefined
  const tasks = sectionOn(layout, 'tasks') ? tasksGroup(home.summary) : undefined
  const facts = dayLine({
    needs: sectionOn(layout, 'needs') ? home.needs.total : undefined,
    meetings: meeting?.state === 'ready' ? meeting.items : undefined,
    pins: sectionOn(layout, 'numbers') ? live.pins : undefined,
    tasks: tasks?.state === 'ready' ? tasks.items : undefined,
  })
  return <FactLine facts={facts} label="Today in one line" />
}

const RECENT_ARTIFACTS_KEY = ['home-dashboard', 'recent-artifacts'] as const
const UPDATES_KEY = ['home-dashboard', 'updates'] as const

function MorningBrief({
  client,
  home,
  layout,
  since,
  onDismiss,
}: {
  client: Client
  home: ReturnType<typeof useHomeSummary>
  layout: HomeLayout
  since: Date
  onDismiss: () => void
}) {
  const live = useLivePins(client)
  const updates = useQuery({ queryKey: UPDATES_KEY, queryFn: client.updates })
  const needsGone = home.needs.failed && home.needs.total === undefined
  const pending =
    (home.needs.total === undefined && !needsGone) ||
    !live.settled ||
    updates.isPending ||
    home.summary.schedules === undefined
  if (pending) return null
  const items = morningBrief({
    since,
    schedules: home.summary.schedules,
    pins: sectionOn(layout, 'numbers') ? live.pins : undefined,
    updates: updates.data,
    needs: sectionOn(layout, 'needs') ? home.needs.total : undefined,
  })
  if (items.length === 0) return <TodayLine client={client} home={home} layout={layout} />
  return (
    <BriefCard
      title="Since you were last here"
      meta={<Timestamp value={since} focusable={false} />}
      items={items}
      onDismiss={onDismiss}
    />
  )
}

export function DayLead({
  client,
  home,
  layout,
  userId,
}: {
  client: Client
  home: ReturnType<typeof useHomeSummary>
  layout: HomeLayout
  userId: string
}) {
  const visit = useBriefVisit(userId)
  if (visit.open)
    return (
      <MorningBrief
        client={client}
        home={home}
        layout={layout}
        since={visit.since}
        onDismiss={visit.dismiss}
      />
    )
  return <TodayLine client={client} home={home} layout={layout} />
}

function PickUp({ client }: { client: Client }) {
  const artifacts = useQuery({ queryKey: RECENT_ARTIFACTS_KEY, queryFn: client.recentArtifacts })
  const items = recentArtifacts(artifacts.data ?? [])
  const link = { label: 'All artifacts', href: '/artifacts' }
  if (items.length === 0 && !artifacts.isPending)
    return <LandingCard title="Recent artifacts" link={link} empty="No artifacts yet" />
  return (
    <LandingSection
      title="Recent artifacts"
      aside={
        <AppLink href={link.href} className="landing-card__link">
          {link.label}
        </AppLink>
      }
    >
      <LandingArtifacts
        label="Artifacts you worked on recently"
        items={items}
        loading={artifacts.isPending}
      />
    </LandingSection>
  )
}

function NewForYou({ client, unread }: { client: Client; unread?: number }) {
  const updates = useQuery({ queryKey: UPDATES_KEY, queryFn: client.updates })
  const { shown, more, total } = newForYou(updates.data ?? [], unread)
  return (
    <LandingCard
      title="New for you"
      count={total || undefined}
      link={{ label: 'Inbox', href: '/inbox?tab=updates' }}
      loading={updates.isPending}
      empty={shown.length === 0 ? 'You’re caught up' : undefined}
    >
      {shown.map((row) => (
        <ListRow
          key={row.key}
          size="large"
          href={row.href}
          mark={<InboxMark kind={row.item.kind} targetType={row.item.target_type} size={40} />}
          title={row.title}
          sub={row.sub}
          clamp={1}
          trailing={
            <span className="landing-card__when">
              <Timestamp value={row.at} mode="relative" focusable={false} />
              <span className="landing-card__unread" aria-hidden="true" />
              <span className="tw:sr-only">, unread</span>
            </span>
          }
        />
      ))}
      {more > 0 && (
        <AppLink href="/inbox?tab=updates" className="landing-card__more">
          See all in Inbox
        </AppLink>
      )}
    </LandingCard>
  )
}

export function NoDataYet({ askHref }: { askHref: string }) {
  return (
    <LandingEmpty
      title="You don’t have access to any data yet"
      action={
        <Button asChild variant="secondary">
          <AppLink href={askHref}>Ask an admin for access</AppLink>
        </Button>
      }
    >
      Your admin decides which data each team can use. Ask for access and your numbers will appear
      here as soon as it’s granted.
    </LandingEmpty>
  )
}

export function HomeBlocks({
  client,
  home,
  isAdmin,
  layout,
  onCustomize,
  askHref = '/library',
  editing = false,
  onLayout,
  userId = '',
  onTrack,
  brand,
}: {
  client: Client
  home: ReturnType<typeof useHomeSummary>
  isAdmin: boolean
  layout: HomeLayout
  onCustomize: () => void
  askHref?: string
  editing?: boolean
  onLayout?: (layout: HomeLayout, message?: string) => void
  userId?: string
  onTrack?: (text: string) => void
  brand?: string
}) {
  const now = new Date()
  const { summary } = home
  const noData = useNoData(client, summary)
  const meetingGroup = dayGroups(summary, layout)[0]
  const urgent = useUrgentDay(
    userId,
    urgentSections({
      needs: home.needs.group.state === 'ready' ? home.needs.group.items : [],
      meetings: meetingGroup?.state === 'ready' ? meetingGroup.items : [],
      now,
    }),
    now,
  )
  const pins = useQuery({ queryKey: PINS_KEY, queryFn: client.pins })
  const updates = useQuery({ queryKey: UPDATES_KEY, queryFn: client.updates })
  const artifacts = useQuery({ queryKey: RECENT_ARTIFACTS_KEY, queryFn: client.recentArtifacts })
  if (noData && !isAdmin) return <NoDataYet askHref={askHref} />
  const runs =
    summary.schedules === undefined || summary.schedules === null
      ? summary.schedules
      : todayRuns(summary.schedules, now)
  const needs = sectionOn(layout, 'needs') ? (
    <NeedsYouCard
      group={home.needs.group}
      total={home.needs.total}
      now={now}
      onRetry={home.retryAgents}
    />
  ) : null
  const today = sectionOn(layout, 'today') ? (
    <TodayCard
      runs={runs}
      showRuns={todayOn(layout, 'runs')}
      groups={dayGroups(summary, layout)}
      now={now}
      onRetry={home.retrySchedules}
    />
  ) : null
  const tasks = tasksGroup(summary)
  const tasksShown =
    sectionOn(layout, 'tasks') && (tasks.state !== 'not-offered' || sectionChosen(layout, 'tasks'))
  const blocks: Partial<Record<HomeSection, ReactNode>> = {
    numbers: sectionOn(layout, 'numbers') ? (
      <Tiles
        client={client}
        isAdmin={isAdmin}
        editing={editing}
        results={summary.schedules ? agentResults(summary.schedules, now) : []}
        onTrack={onTrack}
        brand={brand}
      />
    ) : null,
    needs,
    today,
    tasks: tasksShown ? <TasksCard group={tasks} now={now} /> : null,
    new: sectionOn(layout, 'new') ? (
      <NewForYou client={client} unread={home.updatesUnread} />
    ) : null,
    pickup: sectionOn(layout, 'pickup') ? <PickUp client={client} /> : null,
  }
  const loading: Partial<Record<HomeSection, boolean>> = {
    numbers: pins.isPending,
    needs: home.needs.group.state === 'loading',
    today: todayOn(layout, 'runs') && runs === undefined,
    tasks: tasks.state === 'loading',
    new: updates.isPending,
    pickup: artifacts.isPending,
  }
  const own = sectionOrder(layout).filter((key) => blocks[key])
  const lifted = movedOrder(own, urgent.moved)
  const flagged = new Map<HomeSection, MovedUp>(
    urgent.moved
      .filter(
        (m) => lifted.indexOf(m.section) >= 0 && lifted.indexOf(m.section) < own.indexOf(m.section),
      )
      .map((m) => [m.section, m]),
  )
  const keep = (key: HomeSection) => {
    urgent.setKept(true)
    toast('Keeping your order today', '', {
      id: 'home-urgent',
      action: { label: 'Undo', onClick: () => urgent.setKept(false) },
    })
    requestAnimationFrame(() => {
      const heading = document.querySelector<HTMLElement>(
        `.landing-arrange__item[data-key="${key}"] :is(h2, h3)`,
      )
      if (!heading) return
      heading.tabIndex = -1
      heading.focus({ preventScroll: true })
    })
  }
  const flag = (key: HomeSection) => {
    const moved = flagged.get(key)
    if (!moved) return undefined
    return editing ? (
      <>
        <span className="landing-arrange__flag-label">Moved up today</span>
        <span>because {moved.reason}. Here it stays in your order.</span>
      </>
    ) : (
      <>
        <span className="landing-arrange__flag-label">Moved up today</span>
        <span>{moved.reason}</span>
        <ButtonInline color="link" onClick={() => keep(key)}>
          Keep my order
        </ButtonInline>
      </>
    )
  }
  const items = (editing ? own : lifted).flatMap((key) => {
    const node = blocks[key]
    if (!node) return []
    return [
      {
        key,
        label: sectionLabel(key),
        width: sectionWidth(layout, key),
        node,
        note: flag(key),
        loading: loading[key],
        tools:
          key === 'today' && onLayout ? (
            <TodaySources layout={layout} onChange={onLayout} connections={summary.connections} />
          ) : undefined,
      },
    ]
  })
  const hidden = sectionOrder(layout)
    .filter((key) => !sectionOn(layout, key))
    .map((key) => ({ key, label: sectionLabel(key) }))
  if (items.length === 0 && !editing)
    return (
      <p className="landing-quiet">
        Your Home is empty · <CustomizeLink onClick={onCustomize} />
      </p>
    )
  return (
    <LandingArrange
      label="Home sections"
      items={items}
      editing={editing}
      memory="home"
      hidden={hidden}
      onReorder={
        onLayout ? (keys) => onLayout(reordered(layout, keys as HomeSection[])) : undefined
      }
      onWidth={
        onLayout ? (key, width) => onLayout(widened(layout, key as HomeSection, width)) : undefined
      }
      onHide={
        onLayout
          ? (key) =>
              onLayout(
                toggled(layout, `section:${key}`, false),
                `${sectionLabel(key as HomeSection)} hidden`,
              )
          : undefined
      }
    />
  )
}
