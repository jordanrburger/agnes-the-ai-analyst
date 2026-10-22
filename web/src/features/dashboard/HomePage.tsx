import { Button } from '@keboola/design'
import { FileText, Inbox } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { useQuery, type UseQueryResult } from '@tanstack/react-query'
import {
  AppLink,
  LandingArrange,
  LandingArtifacts,
  LandingCard,
  LandingEmpty,
  LandingSection,
  ListRow,
  SectionEmpty,
  StateView,
  Timestamp,
} from '../../patterns'
import { PINS_KEY, type HomeSummary, type homeDashboardApi } from './api'
import { authorizeHref } from '../my-connections/ConnectionCard'
import type { ConnectionSource } from '../my-connections/api'
import { toolHref } from '../my-connections/toolCard'
import { NeedsYouCard, TasksCard, TodayCard } from './YourDay'
import { connectionGroup, type DayGroup } from './dayModel'
import { useNeedsYou } from './needsYouSource'
import type { ApiClient } from '../../api/client'
import { agentResults, newForYou, recentArtifacts, seesNoData, todayRuns } from './model'
import { InboxMark } from '../notifications/InboxMark'
import { CustomizeLink } from './HomeCustomize'
import { Tiles } from './Tiles'
import {
  reordered,
  sectionChosen,
  sectionLabel,
  sectionOn,
  sectionOrder,
  sectionWidth,
  todayOn,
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
    needs: { group: needs.group, total: needs.total },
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

function PickUp({ client }: { client: Client }) {
  const artifacts = useQuery({
    queryKey: ['home-dashboard', 'recent-artifacts'],
    queryFn: client.recentArtifacts,
  })
  const items = recentArtifacts(artifacts.data ?? [])
  return (
    <LandingSection
      title="Recent artifacts"
      aside={
        <AppLink href="/artifacts" className="landing-card__link">
          All artifacts
        </AppLink>
      }
    >
      {items.length === 0 ? (
        artifacts.isPending ? (
          <StateView state="loading" size="inline" message="Loading recent artifacts" />
        ) : (
          <SectionEmpty icon={<FileText />} title="No artifacts yet">
            Reports and apps you make or open show up here.
          </SectionEmpty>
        )
      ) : (
        <LandingArtifacts label="Artifacts you worked on recently" items={items} />
      )}
    </LandingSection>
  )
}

function NewForYou({ client, unread }: { client: Client; unread?: number }) {
  const updates = useQuery({ queryKey: ['home-dashboard', 'updates'], queryFn: client.updates })
  const { shown, more, total } = newForYou(updates.data ?? [], unread)
  return (
    <LandingCard
      title="New for you"
      count={total || undefined}
      link={{ label: 'Inbox', href: '/inbox?tab=updates' }}
    >
      {shown.length === 0 &&
        (updates.isPending ? (
          <StateView state="loading" size="inline" message="Loading updates" />
        ) : (
          <SectionEmpty icon={<Inbox />} title="You’re caught up">
            Updates on artifacts, agents and shares you follow show up here.
          </SectionEmpty>
        ))}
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
}: {
  client: Client
  home: ReturnType<typeof useHomeSummary>
  isAdmin: boolean
  layout: HomeLayout
  onCustomize: () => void
  askHref?: string
  editing?: boolean
  onLayout?: (layout: HomeLayout) => void
}) {
  const now = new Date()
  const { summary } = home
  const noData = useNoData(client, summary)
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
        results={summary.schedules ? agentResults(summary.schedules, now) : []}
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
  const items = sectionOrder(layout).flatMap((key) => {
    const node = blocks[key]
    return node ? [{ key, label: sectionLabel(key), width: sectionWidth(layout, key), node }] : []
  })
  if (items.length === 0)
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
      onReorder={
        onLayout ? (keys) => onLayout(reordered(layout, keys as HomeSection[])) : undefined
      }
      onWidth={
        onLayout ? (key, width) => onLayout(widened(layout, key as HomeSection, width)) : undefined
      }
    />
  )
}
