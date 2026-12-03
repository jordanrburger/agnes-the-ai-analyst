import { Button } from '@keboola/design'
import { Bot, ChartLine, MessageCircle } from '@keboola/design/icons'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query'
import { AppLink, ListRow, Timestamp } from '../../patterns'
import { CtaTile } from '../../patterns/ConnectTile'
import { FactLine } from '../../patterns/FactLine'
import { LandingArrange } from '../../patterns/LandingArrange'
import {
  LandingArtifacts,
  LandingCard,
  LandingEmpty,
  LandingSection,
} from '../../patterns/LandingPage'
import { SectionFailed } from '../../patterns/SectionEmpty'
import { StartHere } from '../../patterns/StartHere'
import {
  PINS_KEY,
  type DayFeedKind,
  type HomeFeatures,
  type HomeSummary,
  type homeDashboardApi,
} from './api'
import { authorizeHref } from '../my-connections/ConnectionCard'
import type { ConnectionSource } from '../my-connections/api'
import { toolHref } from '../my-connections/toolCard'
import { ConnectGroupTile, NeedsYouCard, TasksCard, TodayCard } from './YourDay'
import { DayPanelProvider } from './DayPanelProvider'
import { AskPrompts } from '../../patterns/AskBar'
import { artifactStarters } from './artifactStarters'
import { Triage, TriageWeek, WhatsNext, WorkspaceSection } from './UpNext'
import { DoneForYou } from './DoneForYou'
import { connectionGroup, withFeed, withMentions, type DayGroup } from './dayModel'
import { useNeedsYou } from './needsYouSource'
import { dayLine } from './dayLine'
import { useLivePins } from './livePins'
import type { ApiClient } from '../../api/client'
import { RAIL_SESSIONS_KEY } from '../../chrome/history/RailHistory'
import { isNewcomer } from './starters'
import {
  agentResults,
  isResumableChat,
  newForYou,
  recentArtifacts,
  seesNoData,
  suggestedNumbers,
  todayRuns,
  type DaySignals,
} from './model'
import { InboxMark } from '../notifications/InboxMark'
import { ALL_ARTIFACTS_HREF } from '../artifacts-filters/rememberedPlace'
import { CustomizeLink, TodaySources } from './HomeCustomize'
import { AddTileDialog } from './AddTileDialog'
import { Tiles } from './Tiles'
import { lastHomeShape, useRememberHome } from './lastShape'
import {
  isDefaultLayout,
  COLUMN_SECTIONS,
  columnOrder,
  columnReordered,
  reordered,
  sectionAvailable,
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
import { currentBrand } from '../../brand'

type Client = ReturnType<typeof homeDashboardApi>

const loaded = <T,>(query: UseQueryResult<T>): T | null | undefined =>
  query.isError ? null : query.data

function useNow(): Date {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const tick = window.setInterval(() => setNow(new Date()), 60_000)
    return () => window.clearInterval(tick)
  }, [])
  return now
}

const DAY_KEY = (kind: DayFeedKind) => ['home-dashboard', 'day', kind] as const

export function useHomeSummary(api: ApiClient, client: Client, isAdmin = false) {
  const queryClient = useQueryClient()
  const [retries, setRetries] = useState<Partial<Record<DayFeedKind, number>>>({})
  const needs = useNeedsYou(api, isAdmin, {}, { agentProfiles: client.features.agents })
  const connections = useQuery({
    queryKey: ['home-dashboard', 'connections'],
    queryFn: client.connections,
  })
  const signedIn = (kind: 'meeting' | 'task') =>
    connectionGroup(kind, connections.data, connectHref).state === 'ready'
  const meetings = useQuery({
    queryKey: DAY_KEY('meetings'),
    queryFn: () => client.day('meetings'),
    enabled: signedIn('meeting'),
    staleTime: 60_000,
    refetchInterval: 5 * 60_000,
  })
  const tasks = useQuery({
    queryKey: DAY_KEY('tasks'),
    queryFn: () => client.day('tasks'),
    enabled: signedIn('task'),
    staleTime: 60_000,
  })
  const summary: HomeSummary = {
    ...needs.summary,
    connections: loaded(connections),
    meetings: loaded(meetings),
    tasks: loaded(tasks),
    retries,
  }
  const meetingsOk = meetings.data?.state === 'ready'
  const tasksOk = tasks.data?.state === 'ready'
  useEffect(() => {
    if (meetingsOk || tasksOk)
      setRetries((prev) => {
        const next = { ...prev, ...(meetingsOk && { meetings: 0 }), ...(tasksOk && { tasks: 0 }) }
        return next.meetings === prev.meetings && next.tasks === prev.tasks ? prev : next
      })
  }, [meetingsOk, tasksOk])
  const retryDay = (kind: DayFeedKind) => () => {
    setRetries((prev) => ({ ...prev, [kind]: (prev[kind] ?? 0) + 1 }))
    void queryClient.fetchQuery({ queryKey: DAY_KEY(kind), queryFn: () => client.day(kind, true) })
  }
  return {
    summary,
    retryMeetings: retryDay('meetings'),
    retryTasks: retryDay('tasks'),
    needs: { group: needs.group, total: needs.total, failed: needs.failed },
    updatesUnread: needs.counts.data?.updates_unread,
    retryAgents: needs.retryAgents,
    retryInbox: needs.retryInbox,
    retrySchedules: needs.retrySchedules,
  }
}

const connectHref = (source: ConnectionSource) =>
  source.auth_kind === 'oauth' && source.can_act
    ? authorizeHref(source.id, 'home')
    : toolHref(`source:${source.id}`)

export function dayGroups(summary: HomeSummary, layout: HomeLayout): DayGroup[] {
  if (!todayOn(layout, 'meeting')) return []
  const group = withFeed(
    connectionGroup('meeting', summary.connections, connectHref),
    summary.meetings,
    summary.retries?.meetings,
  )
  return group.state === 'not-offered' && layout.today.meeting !== true ? [] : [group]
}

export function tasksGroup(summary: HomeSummary): DayGroup {
  const meetings = withFeed(
    connectionGroup('meeting', summary.connections, connectHref),
    summary.meetings,
  )
  return withMentions(
    withFeed(
      connectionGroup('task', summary.connections, connectHref),
      summary.tasks,
      summary.retries?.tasks,
    ),
    meetings,
  )
}

function useNoData(client: Client, home: ReturnType<typeof useHomeSummary>, isAdmin: boolean) {
  const pins = useQuery({ queryKey: PINS_KEY, queryFn: client.pins })
  const activity = {
    summary: home.summary,
    pins: pins.data?.pins,
    needs: home.needs.total,
    updates: home.updatesUnread,
  }
  const checkCatalog = !isAdmin && seesNoData({ ...activity, tables: [] })
  const tables = useQuery({
    queryKey: ['home-dashboard', 'tables'],
    queryFn: client.tables,
    enabled: checkCatalog,
    staleTime: 5 * 60_000,
  })
  return checkCatalog && seesNoData({ ...activity, tables: tables.data })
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
        ? tasks.items.flatMap((item) =>
            item.kind === 'task' && item.stage !== 'backlog' ? [item] : [],
          )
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
const SHARED_ARTIFACTS_KEY = ['home-dashboard', 'shared-artifacts'] as const
const POPULAR_ARTIFACTS_KEY = ['home-dashboard', 'popular-artifacts'] as const
const UPDATES_KEY = ['home-dashboard', 'updates'] as const

export function DayLead({
  client,
  home,
  layout,
}: {
  client: Client
  home: ReturnType<typeof useHomeSummary>
  layout: HomeLayout
}) {
  return <TodayLine client={client} home={home} layout={layout} />
}

function StartWith({
  client,
  items,
  loading,
  onAsk,
}: {
  client: Client
  items: ReturnType<typeof recentArtifacts>
  loading: boolean
  onAsk?: (text: string) => void
}) {
  const pins = useQuery({ queryKey: PINS_KEY, queryFn: client.pins, enabled: !!onAsk })
  const starters = artifactStarters(pins.data?.pins ?? [])
  return (
    <LandingSection
      title="Artifacts to start with"
      aside={
        <Button asChild variant="invisible" size="small">
          <AppLink href="/artifacts">All artifacts</AppLink>
        </Button>
      }
    >
      {(loading || items.length > 0) && (
        <>
          <h3 className="landing-section__sub">Popular in your workspace</h3>
          <LandingArtifacts
            label="Artifacts people here open most"
            items={items}
            loading={loading}
          />
        </>
      )}
      {onAsk && (
        <>
          <h3 className="landing-section__sub">Make your own</h3>
          <AskPrompts
            label="Artifacts you can make"
            suggestions={starters.map(({ id, label, reason }) => ({ id, label, reason }))}
            loading={pins.isPending ? 3 : 0}
            onPick={(picked) => {
              const prompt = starters.find((s) => s.id === picked.id)?.prompt
              if (prompt) onAsk(prompt)
            }}
          />
        </>
      )}
    </LandingSection>
  )
}

function PickUp({
  client,
  onAsk,
  column = false,
  hold = false,
}: {
  client: Client
  onAsk?: (text: string) => void
  column?: boolean
  hold?: boolean
}) {
  const artifacts = useQuery({ queryKey: RECENT_ARTIFACTS_KEY, queryFn: client.recentArtifacts })
  const items = recentArtifacts(artifacts.data ?? [])
  const link = { label: 'All artifacts', href: ALL_ARTIFACTS_HREF }
  const noneOwn = column && artifacts.isSuccess && items.length === 0
  const shared = useQuery({
    queryKey: SHARED_ARTIFACTS_KEY,
    queryFn: client.sharedArtifacts,
    enabled: noneOwn,
  })
  const sharedItems = recentArtifacts(shared.data ?? [], new Date(), true)
  const noneShared = noneOwn && ((shared.isSuccess && sharedItems.length === 0) || shared.isError)
  const popular = useQuery({
    queryKey: POPULAR_ARTIFACTS_KEY,
    queryFn: client.popularArtifacts,
    enabled: noneShared,
  })
  const popularItems = recentArtifacts(popular.data ?? [], new Date(), true)
  if (noneOwn && (shared.isPending || sharedItems.length > 0))
    return (
      <LandingSection
        title="Shared with you"
        aside={
          <Button asChild variant="invisible" size="small">
            <AppLink href="/artifacts?view=shared">All shared</AppLink>
          </Button>
        }
      >
        <LandingArtifacts
          label="Artifacts shared with you, most opened first"
          items={sharedItems}
          loading={shared.isPending}
        />
      </LandingSection>
    )
  if (noneShared && (onAsk || popular.isPending || popularItems.length > 0))
    return (
      <StartWith client={client} items={popularItems} loading={popular.isPending} onAsk={onAsk} />
    )
  if (artifacts.isError)
    return (
      <LandingCard title="Your artifacts" link={link}>
        <SectionFailed
          title="Your artifacts didn’t load"
          onRetry={() => void artifacts.refetch()}
        />
      </LandingCard>
    )
  if (items.length === 0 && !artifacts.isPending && !hold)
    return (
      <LandingCard
        title="Your artifacts"
        link={link}
        empty="You haven’t made one yet. Ones shared with you are in All artifacts"
      />
    )
  return (
    <LandingSection
      title="Your artifacts"
      aside={
        column ? (
          <Button asChild variant="invisible" size="small">
            <AppLink href={link.href}>{link.label}</AppLink>
          </Button>
        ) : (
          <AppLink href={link.href} className="landing-card__link">
            {link.label}
          </AppLink>
        )
      }
    >
      <LandingArtifacts
        label="Artifacts you made, last edited first"
        items={items}
        loading={artifacts.isPending || hold}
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
      empty={shown.length === 0 && !updates.isError ? 'You’re caught up' : undefined}
    >
      {updates.isError && (
        <SectionFailed title="Your updates didn’t load" onRetry={() => void updates.refetch()} />
      )}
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

export function NoDataYet({ askHref, numbers }: { askHref: string; numbers?: ReactNode }) {
  const empty = (
    <LandingEmpty
      title="You don’t have access to any data yet"
      action={
        <Button asChild variant="secondary">
          <AppLink href={askHref}>Ask an admin for access</AppLink>
        </Button>
      }
    >
      Your admin decides which data each team can use. Ask for access and you can start asking
      questions as soon as it’s granted.
    </LandingEmpty>
  )
  if (!numbers) return empty
  return (
    <div className="tw:flex tw:flex-col tw:gap-6">
      {empty}
      {numbers}
    </div>
  )
}

const ASK_TOUR =
  'Give me a quick tour of the data I can explore here, and suggest a good first question.'

export type StartStep = 'ask' | 'calendar' | 'agent' | 'pin' | 'linear'

const START_STEP_KEYS: readonly string[] = ['ask', 'calendar', 'agent', 'pin', 'linear']

const isStartStep = (step: string): step is StartStep => START_STEP_KEYS.includes(step)

const HELD: ReadonlySet<HomeSection> = new Set(['needs', 'today', 'tasks', 'new', 'pickup'])

const held = (key: HomeSection, client: Client) =>
  key === 'pickup' ? (
    <PickUp client={client} hold />
  ) : (
    <LandingCard title={sectionLabel(key)} loading />
  )

const START_STEPS = 4

const canConnect = (group?: DayGroup) =>
  group?.state === 'not-connected' || group?.state === 'expired'

export function startSteps({
  features,
  canAsk,
  pinned = false,
  meeting,
  tasks,
}: {
  features: HomeFeatures
  canAsk: boolean
  pinned?: boolean
  meeting?: DayGroup
  tasks?: DayGroup
}): StartStep[] {
  const steps: (StartStep | false)[] = [
    canAsk && 'ask',
    canConnect(meeting) && 'calendar',
    features.agents && canAsk && 'agent',
    features.artifacts && !pinned && 'pin',
    canConnect(tasks) && 'linear',
  ]
  return steps.filter((step): step is StartStep => !!step).slice(0, START_STEPS)
}

type Fill = 'pending' | 'empty' | 'content'

const fillOf = (pending: boolean, failed: boolean, has: boolean): Fill =>
  pending ? 'pending' : failed || has ? 'content' : 'empty'

function StartHereArea({
  lead,
  client,
  steps,
  meeting,
  tasks,
  brand,
  onAsk,
  onTrack,
}: {
  lead?: ReactNode
  client: Client
  steps: StartStep[]
  meeting?: DayGroup
  tasks?: DayGroup
  brand: string
  onAsk?: (text: string) => void
  onTrack?: (text: string) => void
}) {
  const [adding, setAdding] = useState(false)
  if (steps.length === 0) return <>{lead}</>
  const tiles: Record<StartStep, ReactNode> = {
    ask: (
      <CtaTile
        key="ask"
        mark={<MessageCircle size={18} />}
        title={`Ask ${brand} about your data`}
        hint="Start with a quick tour of what you can explore"
        onClick={() => onAsk?.(ASK_TOUR)}
      />
    ),
    calendar: meeting ? <ConnectGroupTile key="calendar" group={meeting} /> : null,
    agent: (
      <CtaTile
        key="agent"
        mark={<Bot size={18} />}
        title="Set up an agent"
        hint="An assistant that does a recurring job for you"
        href="/agents"
      />
    ),
    pin: (
      <CtaTile
        key="pin"
        mark={<ChartLine size={18} />}
        title="Add a number"
        hint="Keep a number you check every day live here"
        onClick={() => setAdding(true)}
      />
    ),
    linear: tasks ? <ConnectGroupTile key="linear" group={tasks} /> : null,
  }
  return (
    <>
      <StartHere line={`Your Home fills in as you use ${brand}`} lead={lead}>
        {steps.map((step) => tiles[step])}
      </StartHere>
      {steps.includes('pin') && (
        <AddTileDialog
          open={adding}
          client={client}
          full={false}
          onClose={() => setAdding(false)}
          brand={brand}
          onTrack={onTrack}
        />
      )}
    </>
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
  onTrack,
  onAsk,
  brand = currentBrand().full,
  viewer,
}: {
  client: Client
  home: ReturnType<typeof useHomeSummary>
  isAdmin: boolean
  layout: HomeLayout
  onCustomize: () => void
  askHref?: string
  editing?: boolean
  onLayout?: (layout: HomeLayout, message?: string) => void
  onTrack?: (text: string) => void
  onAsk?: (text: string) => void
  brand?: string
  viewer?: string
}) {
  const now = useNow()
  const { summary } = home
  const { features } = client
  const on = (key: HomeSection) => sectionOn(layout, key) && sectionAvailable(features, key)
  const noData = useNoData(client, home, isAdmin)
  const meetingGroup = dayGroups(summary, layout)[0]
  const pins = useQuery({ queryKey: PINS_KEY, queryFn: client.pins })
  const updates = useQuery({ queryKey: UPDATES_KEY, queryFn: client.updates })
  const [latch, setLatch] = useState<boolean | null>(null)
  const [remembered] = useState(() => lastHomeShape(viewer))
  const leadRef = useRef<HTMLDivElement>(null)
  const artifacts = useQuery({ queryKey: RECENT_ARTIFACTS_KEY, queryFn: client.recentArtifacts })
  const runs =
    summary.schedules === undefined || summary.schedules === null
      ? summary.schedules
      : todayRuns(summary.schedules, now)
  const needs = on('needs') ? (
    <NeedsYouCard
      group={home.needs.group}
      total={home.needs.total}
      now={now}
      onRetry={home.retryAgents}
    />
  ) : null
  const today = on('today') ? (
    <TodayCard
      runs={runs}
      showRuns={todayOn(layout, 'runs')}
      groups={dayGroups(summary, layout)}
      now={now}
      onRetry={home.retrySchedules}
      onRetryMeetings={home.retryMeetings}
    />
  ) : null
  const tasks = tasksGroup(summary)
  const tasksShown =
    on('tasks') && (tasks.state !== 'not-offered' || sectionChosen(layout, 'tasks'))
  const blocks: Partial<Record<HomeSection, ReactNode>> = {
    numbers: on('numbers') ? (
      <Tiles
        client={client}
        isAdmin={isAdmin}
        editing={editing}
        results={summary.schedules ? agentResults(summary.schedules, now) : []}
        onTrack={onTrack}
        brand={brand}
        byAttention
        agents={summary.agents}
      />
    ) : null,
    needs,
    today,
    tasks: tasksShown ? <TasksCard group={tasks} now={now} onRetry={home.retryTasks} /> : null,
    new: on('new') ? <NewForYou client={client} unread={home.updatesUnread} /> : null,
    pickup: on('pickup') ? <PickUp client={client} /> : null,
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
  const items = own.flatMap((key) => {
    const node = blocks[key]
    if (!node) return []
    return [
      {
        key,
        label: sectionLabel(key),
        width: sectionWidth(layout, key),
        node,
        loading: loading[key],
        tools:
          key === 'today' && onLayout ? (
            <TodaySources layout={layout} onChange={onLayout} connections={summary.connections} />
          ) : undefined,
      },
    ]
  })
  const hidden = sectionOrder(layout)
    .filter((key) => sectionAvailable(features, key) && !sectionOn(layout, key))
    .map((key) => ({ key, label: sectionLabel(key) }))
  const results = summary.schedules ? agentResults(summary.schedules, now) : []
  const meetings = meetingGroup?.state === 'ready' ? meetingGroup.items : []
  const runsOn = todayOn(layout, 'runs')
  const fill: Record<HomeSection, Fill> = {
    done: 'empty',
    triage: 'empty',
    numbers: fillOf(
      pins.isPending,
      pins.isError,
      (pins.data?.pins.length ?? 0) + suggestedNumbers(results, 1, now).length > 0,
    ),
    needs: fillOf(
      home.needs.group.state === 'loading',
      home.needs.group.state === 'error' || !!home.needs.group.agentsFailed,
      home.needs.group.items.length > 0,
    ),
    today: fillOf(
      (runsOn && runs === undefined) || meetingGroup?.state === 'loading',
      (runsOn && runs === null) || meetingGroup?.state === 'error',
      (runsOn && !!runs?.length) || meetings.length > 0,
    ),
    tasks: fillOf(tasks.state === 'loading', tasks.state === 'error', tasks.items.length > 0),
    new: fillOf(
      updates.isPending,
      updates.isError,
      newForYou(updates.data ?? [], home.updatesUnread).shown.length > 0,
    ),
    pickup: fillOf(
      artifacts.isPending,
      artifacts.isError,
      recentArtifacts(artifacts.data ?? []).length > 0,
    ),
  }
  const numbersEntry = items.find((item) => item.key === 'numbers' && fill.numbers === 'empty')
  const steps = startSteps({
    features,
    canAsk: !!onAsk,
    pinned: (pins.data?.pins.length ?? 0) > 0 || !!numbersEntry,
    meeting: meetingGroup,
    tasks: tasksShown ? tasks : undefined,
  })
  const kept = items.filter((item) => fill[item.key] !== 'empty')
  const lead = numbersEntry ? [...kept, numbersEntry] : kept
  const settled = items.every((item) => fill[item.key] !== 'pending')
  if (latch === null && settled) setLatch(kept.length <= 1)
  if (latch === true && kept.length > 1) setLatch(false)
  const quiet =
    !editing &&
    isDefaultLayout(layout) &&
    (steps.length > 0 || !!numbersEntry) &&
    latch === true &&
    kept.length <= 1
  const blocked = noData && !isAdmin
  useRememberHome(
    editing
      ? undefined
      : blocked
        ? { kind: 'sections' }
        : quiet
          ? { kind: 'start', lead: lead.map((item) => item.key), steps }
          : latch !== null
            ? { kind: 'sections' }
            : undefined,
    leadRef,
    viewer,
  )
  if (blocked) return <NoDataYet askHref={askHref} numbers={blocks.numbers} />
  const guess = latch === null && !editing ? remembered : undefined
  const guessed =
    guess?.kind === 'start' && guess.steps.length > 0 && isDefaultLayout(layout) ? guess : undefined
  if (quiet || guessed) {
    const shownLead = guessed
      ? guessed.lead.flatMap((key) => items.filter((item) => item.key === key))
      : lead
    return (
      <StartHereArea
        lead={
          shownLead.length > 0 ? (
            <div ref={leadRef}>
              <LandingArrange
                label="Home sections"
                items={shownLead.map((item) => ({ ...item, width: 'full' as const }))}
                memory="home"
              />
            </div>
          ) : undefined
        }
        client={client}
        steps={
          guessed
            ? guessed.steps
                .filter(isStartStep)
                .filter((step) => step !== 'calendar' || meetingGroup)
            : steps
        }
        meeting={meetingGroup}
        tasks={tasks}
        brand={brand}
        onAsk={onAsk}
        onTrack={onTrack}
      />
    )
  }
  const shown =
    latch !== null
      ? items
      : items.map((item) =>
          fill[item.key] === 'empty' && HELD.has(item.key)
            ? { ...item, loading: true, node: held(item.key, client) }
            : item,
        )
  if (items.length === 0 && !editing)
    return (
      <p className="landing-quiet">
        Your Home is empty · <CustomizeLink onClick={onCustomize} />
      </p>
    )
  return (
    <DayPanelProvider client={client}>
      <LandingArrange
        label="Home sections"
        items={shown}
        editing={editing}
        memory="home"
        hidden={hidden}
        onReorder={
          onLayout ? (keys) => onLayout(reordered(layout, keys as HomeSection[])) : undefined
        }
        onWidth={
          onLayout
            ? (key, width) => onLayout(widened(layout, key as HomeSection, width))
            : undefined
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
    </DayPanelProvider>
  )
}

export function HomeColumn({
  api,
  client,
  home,
  isAdmin,
  layout,
  askHref = '/library',
  editing = false,
  onLayout,
  onTrack,
  brand = currentBrand().full,
}: {
  api: ApiClient
  client: Client
  home: ReturnType<typeof useHomeSummary>
  isAdmin: boolean
  layout: HomeLayout
  askHref?: string
  editing?: boolean
  onLayout?: (layout: HomeLayout, message?: string) => void
  onTrack?: (text: string) => void
  brand?: string
}) {
  const now = useNow()
  const { summary } = home
  const { features } = client
  const noData = useNoData(client, home, isAdmin)
  const pinned = useQuery({ queryKey: PINS_KEY, queryFn: client.pins })
  const chats = useQuery({
    queryKey: RAIL_SESSIONS_KEY,
    queryFn: client.recentChats,
    select: (rows) => rows.filter(isResumableChat),
  })
  const newcomer =
    pinned.isSuccess &&
    chats.isSuccess &&
    isNewcomer({
      pins: pinned.data.pins,
      results: agentResults(summary.schedules),
      chats: chats.data,
    })
  const ownArtifacts = useQuery({
    queryKey: RECENT_ARTIFACTS_KEY,
    queryFn: client.recentArtifacts,
    enabled: noData && !isAdmin,
  })
  const hasWork =
    [dayGroups(summary, layout)[0], tasksGroup(summary)].some(
      (group) => group?.state === 'ready' && group.items.length > 0,
    ) || recentArtifacts(ownArtifacts.data ?? []).length > 0
  const on = (key: HomeSection) => sectionOn(layout, key) && sectionAvailable(features, key)
  const blocks: Partial<Record<HomeSection, ReactNode>> = {
    numbers: on('numbers') ? (
      <Tiles
        client={client}
        isAdmin={isAdmin}
        editing={editing}
        results={summary.schedules ? agentResults(summary.schedules, now) : []}
        onTrack={onTrack}
        brand={brand}
        byAttention
        agents={summary.agents}
      />
    ) : null,
    done: on('done') ? (
      <DoneForYou
        results={
          summary.schedules === undefined || summary.schedules === null
            ? summary.schedules
            : agentResults(summary.schedules, now)
        }
        agents={summary.agents}
        onRetry={home.retrySchedules}
        before={<TriageWeek />}
      />
    ) : null,
    triage: on('triage') && isAdmin ? <WorkspaceSection /> : null,
    pickup: on('pickup') ? <PickUp client={client} onAsk={onTrack} column /> : null,
  }
  if (noData && !isAdmin && !hasWork)
    return <NoDataYet askHref={askHref} numbers={blocks.numbers} />
  const items = columnOrder(layout).flatMap((key) => {
    const node = blocks[key]
    return node ? [{ key, label: sectionLabel(key), width: 'full' as const, node }] : []
  })
  const hidden = COLUMN_SECTIONS.filter(
    (key) =>
      sectionAvailable(features, key) && !sectionOn(layout, key) && (key !== 'triage' || isAdmin),
  ).map((key) => ({ key, label: sectionLabel(key) }))
  return (
    <DayPanelProvider client={client}>
      <Triage
        api={api}
        isAdmin={isAdmin}
        needs={home.needs.group}
        meetings={dayGroups(summary, layout)[0]}
        tasks={tasksGroup(summary)}
        now={now}
        onRetryNeeds={home.retryAgents}
        onRetryMeetings={home.retryMeetings}
        onRetryTasks={home.retryTasks}
        onRetryInbox={home.retryInbox}
        agents={summary.agents}
        schedules={summary.schedules}
        doneShown={!!blocks.done}
      >
        {!editing && <WhatsNext newcomer={newcomer} brand={brand} />}
        {items.length > 0 || editing ? (
          <LandingArrange
            label="Home sections"
            items={items}
            editing={editing}
            memory="home"
            hidden={hidden}
            onReorder={
              onLayout
                ? (keys) => onLayout(columnReordered(layout, keys as HomeSection[]))
                : undefined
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
        ) : null}
      </Triage>
    </DayPanelProvider>
  )
}
