import { Button, ButtonInline } from '@keboola/design'
import { ChevronLeftIcon, MessageSquarePlus } from '@keboola/design/icons'
import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { toast } from '../../patterns/toast'
import { RunsOn } from '../computers/ComputerTab'
import { useAgentComputer } from '../computers/api'
import {
  AppLink,
  ActivityList,
  ConfirmAction,
  dateTime,
  Note,
  relativeAgo,
  StateView,
  type ActivityItem,
  type NoteAction,
  type NoteItem,
  type NoteProps,
  type OverflowMenuItem,
  type RowAction,
} from '../../patterns'
import { ActorHeader } from '../../patterns/ActorHeader'
import { DialogHost } from '../../patterns/DialogShell'
import {
  ResourceChip,
  type ResourceChipProps,
  type ResourceKind,
} from '../../patterns/ResourceChip'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { useLookNext } from '../../patterns/look'
import { useAvatarLife } from '../../patterns/motion'
import { SHARING_LABEL, SHARING_PENDING } from '../../patterns/sharing'
import { runStatus, STATUS_WORDS } from '../../patterns/statusWords'
import type { AgentSchedulesApi } from '../agent-schedules/api'
import {
  isStuck,
  fixActions,
  needsAnAdmin,
  needsAttention,
  scheduleHealth,
} from '../agent-schedules/attention'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentReach, AgentRun, AgentsListApi, AgentRunsPage } from './api'
import {
  faceState,
  agentDisplayName,
  agentStatus,
  agentStatusLabel,
  answerHref,
  builderHref,
  chatHref,
  isRecipient,
  runOutcome,
  type AgentIndexRow,
} from './model'
import { fixesConnection, plainError } from './errors'
import { isFailed, RunDrawer, runLabel, runLink, type RunDrawerView } from './RunDrawer'
import { stopFailure, useRunStopping } from './runStop'
import {
  actsAsWords,
  ownerNotConnectedWords,
  possessive,
  reachLine,
  sharedReachWords,
  type ReachAccess,
} from './reachWords'
import { ownerLeftNote } from './UnavailableAgentPane'
import { canChangeLook, useAgentLook } from './AgentLookDialog'
import { AgentAccess, agentAccess } from './AgentAccess'
import { elapsed, sinceDate } from './when'
import {
  Dot,
  isLive,
  Ledger,
  LedgerRow,
  Muted,
  RECENT,
  RecentRuns,
  scheduleBase,
  SectionHead,
  sortSchedules,
} from './agentParts'
import acronyms from './acronyms.json'
import { agentReachKey } from './agentQueries'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { humanError } from '../../api/errorMessages'

type ReachArea = AgentReach['areas'][number]
type ReachItem = NonNullable<ReachArea['items']>[number]
type ReachGroupKey = 'data' | 'files' | 'skills' | 'connections' | 'memory'

const GROUP_ORDER: ReachGroupKey[] = ['data', 'files', 'skills', 'connections', 'memory']
const GROUP_KIND: Record<ReachGroupKey, ResourceKind> = {
  data: 'data',
  files: 'collection',
  skills: 'skill',
  connections: 'connection',
  memory: 'memory',
}
const AREA_WORD: Record<ReachGroupKey, string> = {
  data: 'Data',
  files: 'Files',
  skills: 'Skills',
  connections: 'Connections',
  memory: 'Memory',
}
const GROUP_LABEL: Record<Exclude<ReachGroupKey, 'data'>, string> = {
  files: 'Files',
  skills: 'Skills',
  connections: 'Connections',
  memory: 'Memory',
}
const ITEM_GROUP: Record<string, ReachGroupKey> = {
  data_package: 'data',
  table: 'data',
  collection: 'files',
  skill: 'skills',
  connection: 'connections',
  memory_domain: 'memory',
}
const ITEM_KIND: Record<string, ResourceKind> = {
  data_package: 'data',
  table: 'table',
  collection: 'collection',
  skill: 'skill',
  connection: 'connection',
  memory_domain: 'memory',
}
const AREA_GROUPS: Record<string, ReachGroupKey[]> = {
  data: ['data', 'files'],
  skills: ['skills'],
  connections: ['connections'],
  memory: ['memory'],
}

const CHIPS = 6
const WINDOW = 50

const ACRONYMS = new Set<string>(acronyms)

const friendly = (name: string) =>
  /^[a-z0-9]+(?:[-_][a-z0-9]+)+$/.test(name)
    ? name
        .split(/[-_]+/)
        .map((w, i) =>
          ACRONYMS.has(w) ? w.toUpperCase() : i === 0 ? w[0]!.toUpperCase() + w.slice(1) : w,
        )
        .join(' ')
    : name

interface ReachGroup {
  key: ReachGroupKey
  label: string
  access: ReachAccess
  heading: string | null
  areaOpen: boolean
  openEnded: boolean
  items: ReachItem[]
  hidden: { type: string; count: number; label: string }[]
}

function dataLabel(items: ReachItem[]): string {
  const packages = items.some((i) => i.type === 'data_package')
  const tables = items.some((i) => i.type === 'table')
  if (tables && !packages) return 'Tables'
  if (tables && packages) return 'Data packages & tables'
  return 'Data packages'
}

function areaAccess(area: ReachArea): ReachAccess {
  const given = (area as ReachArea & { access?: ReachAccess | null }).access
  if (given === 'owner' || given === 'viewer') return given
  return area.area === 'connections' ? 'viewer' : 'owner'
}

export function hiddenKind(type: string, group: ReachGroupKey): ResourceKind {
  return ITEM_KIND[type] ?? GROUP_KIND[group]
}

export function reachGroups(areas: ReachArea[], everywhere: boolean): ReachGroup[] {
  const groups = new Map<ReachGroupKey, ReachGroup>()
  for (const area of areas) {
    const keys = AREA_GROUPS[area.area] ?? []
    const hidden = area.hidden?.length
      ? area.hidden
      : area.hidden_count > 0
        ? [{ type: '', count: area.hidden_count, label: area.hidden_label ?? '' }]
        : []
    keys.forEach((key, index) => {
      const items = (area.items ?? []).filter((i) => (ITEM_GROUP[i.type] ?? keys[0]) === key)
      const mine = hidden
        .filter((h) => (ITEM_GROUP[h.type] ?? keys[0]) === key)
        .map((h) => ({
          type: h.type,
          count: h.count,
          label: h.label || `${h.count} you can’t see`,
        }))
      const openEnded = area.open_ended && !everywhere && index === 0
      if (!items.length && !mine.length && !openEnded) return
      groups.set(key, {
        key,
        label: key === 'data' ? dataLabel(items) : GROUP_LABEL[key],
        access: areaAccess(area),
        heading: area.heading ?? null,
        areaOpen: area.open_ended,
        openEnded,
        items,
        hidden: mine,
      })
    })
  }
  return GROUP_ORDER.flatMap((key) => groups.get(key) ?? [])
}

export function reachChip(
  item: ReachItem,
  owner: string | null,
  connectionMarks = false,
): ResourceChipProps {
  const base: ResourceChipProps = {
    kind: ITEM_KIND[item.type] ?? 'data',
    name: connectionMarks ? (item.display_name ?? friendly(item.name)) : friendly(item.name),
    href: item.href ?? undefined,
    logo:
      item.logo || (connectionMarks && item.type === 'connection')
        ? { src: item.logo, seed: item.id ?? item.name }
        : undefined,
  }
  if (item.state === 'expired')
    return {
      ...base,
      state: 'broken',
      stateLabel: 'Your sign-in expired. Reconnect it',
      fixHref: item.fix_href ?? undefined,
    }
  if (item.state === 'not_connected')
    return {
      ...base,
      state: 'warning',
      stateLabel: 'Not connected for you. Connect it',
      fixHref: item.fix_href ?? undefined,
    }
  if (!owner) return base
  if (item.acts_as_owner && ownerBroken(item))
    return {
      ...base,
      href: undefined,
      state: 'broken',
      stateLabel: `Not connected on ${possessive(owner)} side`,
    }
  if (item.acts_as_owner) return { ...base, href: undefined, actsAs: owner }
  return base
}

const ownerBroken = (item: ReachItem) =>
  item.owner_state === 'expired' || item.owner_state === 'not_connected'

function actsAsSentence(item: ReachItem, owner: string): string {
  if (item.acts_as_sentence) return item.acts_as_sentence
  const name = friendly(item.name)
  return ownerBroken(item) ? ownerNotConnectedWords(name, owner) : actsAsWords(name, owner)
}

export function failedOfLast(
  firstAt: string | null | undefined,
  page: AgentRunsPage | undefined,
): string | null {
  if (!page || !firstAt) return null
  const from = Date.parse(firstAt)
  const since = page.data.filter((r) => r.started_at && Date.parse(r.started_at) >= from)
  const reachesStart = since.length < page.data.length || !page.has_more
  const finished = since.filter((r) => !isLive(r.status))
  const failed = finished.filter((r) => isFailed(r.status)).length
  if (!reachesStart || failed < 2) return null
  return failed === finished.length
    ? `The last ${failed} runs failed`
    : `${failed} of the last ${finished.length} runs failed`
}

function ReachPending({ rows }: { rows: number }) {
  return (
    <div className="agent-detail__reach" role="status">
      <span className="tw:sr-only">Loading what it works with…</span>
      {Array.from({ length: rows }, (_, i) => (
        <span key={i} className="agent-detail__reach-skeleton" aria-hidden="true" />
      ))}
    </div>
  )
}

export function AgentDetail({
  agent,
  brand,
  client,
  canChat,
  isAdmin,
  schedules,
  schedulesLoading = false,
  scheduleClient,
  onSchedulesChanged,
  focusSchedule,
  scrollToSchedules = false,
  fullScreen,
  menuItems,
  isHandled,
  onMarkHandled,
  drawerStep = false,
  onDrawerStep = () => undefined,
  onShare,
  onClose,
  connectionMarks = false,
}: {
  agent: AgentIndexRow
  brand: string
  client: AgentsListApi
  canChat: boolean
  isAdmin: boolean
  schedules: ScheduleRow[]
  schedulesLoading?: boolean
  scheduleClient: AgentSchedulesApi
  onSchedulesChanged: () => void
  focusSchedule?: string
  scrollToSchedules?: boolean
  fullScreen: boolean
  menuItems: OverflowMenuItem[]
  isHandled: (schedule: ScheduleRow) => boolean
  onMarkHandled: (schedule: ScheduleRow) => void
  drawerStep?: boolean
  onDrawerStep?: (open: boolean) => void
  onShare?: () => void
  onClose: () => void
  connectionMarks?: boolean
}) {
  const queryClient = useQueryClient()
  const [drawer, setDrawerState] = useState<RunDrawerView | null>(null)
  const expectStep = useRef(false)
  const setDrawer = (next: RunDrawerView | null) => {
    if (next && !drawer) {
      expectStep.current = true
      onDrawerStep(true)
    } else if (!next && drawer && drawerStep) onDrawerStep(false)
    setDrawerState(next)
  }
  useEffect(() => {
    if (drawerStep) expectStep.current = false
    else if (drawer && !expectStep.current) setDrawerState(null)
  }, [drawerStep, drawer])
  const [drawerHost, setDrawerHost] = useState<HTMLElement | null>(null)
  const [stopping, setStopping] = useState<string | null>(null)
  const openRunIn = (run: AgentRun, siblings: AgentRun[], total?: number) =>
    setDrawer({ mode: 'run', run, siblings, total })
  const status = agentStatus(agent)
  const life = useAvatarLife({ running: agent.running, outcome: runOutcome(agent) })
  const lookNext = useLookNext()
  const name = agentDisplayName(agent, brand)
  const slug = agent.slug ?? ''
  const paused = status.key === 'paused'
  const recipient = isRecipient(agent)
  const draft = agent.status !== 'ready' && !agent.is_default
  const canEdit = agent.editable && !recipient
  const canBuild = canEdit && !agent.is_default
  const hasRuns = Boolean(slug) && !agent.is_default
  const ownerFull = agent.ownership.owner_name ?? null
  const ownerFirst = (ownerFull ?? '').split(' ')[0] || 'its owner'
  const reach = useQuery({
    queryKey: agentReachKey(agent.id),
    queryFn: () => client.reach(agent.id),
    retry: false,
  })
  const ownSchedules = useQuery({
    queryKey: ['agent-schedules'],
    queryFn: scheduleClient.list,
    enabled: false,
  })
  const schedulesFailed = !recipient && ownSchedules.isError && schedules.length === 0
  const schedulesPending = schedulesLoading && schedules.length === 0 && agent.counts.schedules > 0
  const { openLook, lookDialog } = useAgentLook(client, brand)
  const runNow = useMutation({
    mutationFn: (s: ScheduleRow) => scheduleClient.runNow(slug, s.id),
    onSuccess: (_, s) => {
      toast(`Started “${s.name}”. It shows up under Runs as it goes.`, 'success')
      onSchedulesChanged()
    },
    onError: (e: Error) => toast('Could not start the run: ' + humanError(e), 'error'),
  })
  const toggle = useMutation({
    mutationFn: (s: ScheduleRow) => scheduleClient.update(slug, s.id, { enabled: !s.enabled }),
    onSuccess: (_, s) => {
      toast(s.enabled ? `Paused “${s.name}”.` : `Resumed “${s.name}”.`, 'success')
      onSchedulesChanged()
    },
    onError: (e: Error) => toast('Could not change the schedule: ' + humanError(e), 'error'),
  })
  const runStop = useRunStopping(client)
  const stop = useMutation({
    mutationFn: (runId: string) => client.stopRun(runId),
    onSuccess: () => {
      toast('Stopping the run. It ends at its next safe point.', 'success')
      setDrawer(null)
      onSchedulesChanged()
    },
    onError: (e: Error) => {
      const failure = stopFailure(e)
      toast(failure.text, failure.kind)
      if (failure.finished) onSchedulesChanged()
    },
  })
  const [dismissed, setDismissed] = useState<ReadonlySet<string>>(() => new Set())
  const hide = (keys: string[], hidden: boolean) =>
    setDismissed((prev) => {
      const next = new Set(prev)
      for (const key of keys) {
        if (hidden) next.add(key)
        else next.delete(key)
      }
      return next
    })
  const [hiddenStuck, setHiddenStuck] = useState<ReadonlySet<string>>(() => new Set())
  const dismissStuck = useMutation({
    mutationFn: (runId: string) => scheduleClient.acknowledgeRun(slug, runId),
    onSuccess: () => onSchedulesChanged(),
    onError: (e: Error, runId) => {
      setHiddenStuck((prev) => {
        const next = new Set(prev)
        next.delete(runId)
        return next
      })
      toast('Could not dismiss the run: ' + humanError(e), 'error')
    },
  })
  const hideStuck = (runId: string) => {
    focusAfterDismiss.current = true
    setHiddenStuck((prev) => new Set(prev).add(runId))
    dismissStuck.mutate(runId)
  }
  const runKey = (s: ScheduleRow) => `run:${s.last_run?.id ?? s.id}`
  const markHandled = (s: ScheduleRow) => {
    if (isHandled(s)) return
    focusAfterDismiss.current = true
    onMarkHandled(s)
  }

  const pane = useRef<HTMLDivElement>(null)
  const scroller = useRef<HTMLDivElement>(null)
  const focusAfterDismiss = useRef(false)
  useEffect(() => {
    if (!focusSchedule) return
    const box = scroller.current
    const row = box?.querySelector<HTMLElement>(`[data-activity-id="${CSS.escape(focusSchedule)}"]`)
    if (!box || !row) return
    const offset = row.getBoundingClientRect().top - box.getBoundingClientRect().top
    const top = box.scrollTop + offset - box.clientHeight / 2 + row.offsetHeight / 2
    if (typeof box.scrollTo === 'function')
      box.scrollTo({ top: Math.max(0, top), behavior: 'smooth' })
    else box.scrollTop = Math.max(0, top)
  }, [focusSchedule, schedules.length])
  useEffect(() => {
    if (fullScreen) pane.current?.focus({ preventScroll: true })
  }, [fullScreen])
  const scheduleTotal = schedules.length
  useEffect(() => {
    if (!scrollToSchedules || focusSchedule || !scheduleTotal) return
    const box = scroller.current
    const section = box?.querySelector<HTMLElement>('[data-section="schedules"]')
    if (!box || !section) return
    const top =
      box.scrollTop + section.getBoundingClientRect().top - box.getBoundingClientRect().top - 24
    if (typeof box.scrollTo === 'function') box.scrollTo({ top: Math.max(0, top) })
    else box.scrollTop = Math.max(0, top)
  }, [scrollToSchedules, focusSchedule, scheduleTotal])

  const chat = agent.is_default ? '/chat' : chatHref(agent)
  const recentRuns = (ref: string | undefined) =>
    queryClient.fetchQuery({
      queryKey: ['agent-runs', slug, 'recent', ref ?? 'all'],
      queryFn: () => client.runs(slug, undefined, { triggerRef: ref, limit: RECENT }),
    })
  const runRequest = useRef(0)
  const openRunById = async (id: string | undefined, scheduleId?: string) => {
    const schedule = schedules.find((s) => s.id === scheduleId)
    const request = ++runRequest.current
    const show = (run: AgentRun, siblings: AgentRun[], total?: number) => {
      if (request === runRequest.current) openRunIn(run, siblings, total)
    }
    try {
      if (!slug) throw new Error('no runs')
      if (!id) {
        const latest = (await recentRuns(scheduleId)).data
        const run = latest.find((r) => isFailed(r.status) || r.needs_attention)
        if (!run) throw new Error('no run')
        return show(run, latest, schedule?.run_count)
      }
      const run = await queryClient.fetchQuery({
        queryKey: ['agent-run', slug, id],
        queryFn: () => client.run(slug, id),
      })
      const ref = scheduleId ?? run.trigger_ref ?? undefined
      const latest = ref ? await recentRuns(ref).catch(() => null) : null
      const siblings = latest?.data.some((r) => r.id === run.id) ? latest.data : [run]
      show(run, siblings, schedules.find((s) => s.id === ref)?.run_count)
    } catch {
      if (request !== runRequest.current) return
      setDrawer({ mode: 'history', filter: schedule ? { source: [schedule.name] } : {} })
    }
  }

  const problems = schedules
    .filter(needsAttention)
    .filter((s) => !isHandled(s))
    .sort((x, y) => {
      const fx = x.attention_summary!.all_failed ? 0 : 1
      const fy = y.attention_summary!.all_failed ? 0 : 1
      return (
        fx - fy ||
        (y.attention_summary!.last_at ?? '').localeCompare(x.attention_summary!.last_at ?? '')
      )
    })

  const repeated = problems.filter(
    (s) => s.attention_summary!.all_failed && s.attention_summary!.count > 1,
  )
  const windows = useQueries({
    queries: repeated.map((s) => ({
      queryKey: ['agent-runs', slug, 'window', s.id],
      queryFn: () => client.runs(slug, undefined, { triggerRef: s.id, limit: WINDOW }),
      enabled: Boolean(slug),
      retry: false,
    })),
  })
  const windowOf = (s: ScheduleRow) => windows[repeated.indexOf(s)]?.data

  const handled = {
    dismissLabel: (s: ScheduleRow) => `Mark “${s.name}” as handled`,
    dismissHint: 'Mark as handled',
  }

  const problemItem = (s: ScheduleRow): NoteItem => {
    const a = s.attention_summary!
    const failed = a.all_failed || a.last_status === 'failed'
    const when = a.last_at ? relativeAgo(a.last_at) : null
    const error = plainError(a.last_message, a.last_error_code)
    const issue = failed && fixesConnection(error) ? s.connection_issues[0] : undefined
    const aiSetup = error?.cause === 'ai_setup'
    const dismissIt = () => markHandled(s)
    const toFix = (f: RowAction | undefined): NoteAction | undefined =>
      !f
        ? undefined
        : f.href
          ? { label: f.label, href: f.href }
          : { label: f.label, onClick: f.onClick! }
    if (a.last_status === 'needs_input') {
      const href = answerHref(agent, a.last_message, {
        schedule: s.name,
        runUrl: runLink(agent, s.id),
      })
      return {
        id: s.id,
        tone: 'warn',
        title: (
          <>
            <b>{s.name}</b> asked: “{a.last_message ?? 'a question'}”
          </>
        ),
        detail: `${when ? `${when[0]!.toUpperCase()}${when.slice(1)}. ` : ''}Its next run goes ahead anyway.`,
        action: href ? { label: 'Answer', href } : undefined,
        onDismiss: dismissIt,
        dismissLabel: handled.dismissLabel(s),
        dismissHint: handled.dismissHint,
      }
    }
    const fixes = fixActions(
      s,
      isAdmin,
      (row) => runNow.mutate(row),
      () => void openRunById(s.attention_run_ids?.[0], s.id),
    )
    const retry: RowAction | undefined =
      failed && canEdit && slug && !aiSetup
        ? { label: 'Run again', onClick: () => runNow.mutate(s) }
        : undefined
    const action: NoteAction | undefined = issue
      ? {
          label: issue.kind === 'expired' ? `Reconnect ${issue.name}` : `Connect ${issue.name}`,
          href: issue.href,
        }
      : aiSetup
        ? { label: 'See run', onClick: () => void openRunById(s.attention_run_ids?.[0], s.id) }
        : toFix(fixes.find((f) => f.label !== 'See runs') ?? retry ?? fixes[0])
    const what = issue
      ? issue.kind === 'expired'
        ? `its ${issue.name} connection expired`
        : `couldn't reach ${issue.name}`
      : a.last_status === 'needs_attention'
        ? 'needs your OK to use a tool'
        : 'failed'
    const since = sinceDate(a.first_at)
    const count =
      a.count > 1 && a.all_failed && since
        ? (failedOfLast(a.first_at, windowOf(s)) ?? `Failed ${a.count}× ${since}`)
        : when
          ? `Failed ${when}`
          : null
    const admin = aiSetup
      ? isAdmin
        ? 'It has to be set up on the server.'
        : 'An admin needs to set it up.'
      : needsAnAdmin(s, isAdmin)
        ? `An admin has to fix this: ${a.fix?.label}.`
        : null
    return {
      id: s.id,
      tone: failed ? 'danger' : 'warn',
      title: (
        <>
          <b>{s.name}</b> {what}
        </>
      ),
      detail: [count, issue ? null : error?.text, admin].filter(Boolean).join(' · ') || undefined,
      action,
      onDismiss: dismissIt,
      dismissLabel: handled.dismissLabel(s),
      dismissHint: handled.dismissHint,
    }
  }

  const isFailure = (s: ScheduleRow) =>
    s.attention_summary!.all_failed || s.attention_summary!.last_status === 'failed'
  const stuckSchedules = schedules.filter((s) => isStuck(s))
  const stuckItems: NoteItem[] = stuckSchedules
    .filter(
      (s) =>
        !s.last_run?.stuck_dismissed_at && (!s.last_run?.id || !hiddenStuck.has(s.last_run.id)),
    )
    .map((s) => {
      const run = s.last_run!
      return {
        id: `stuck:${s.id}`,
        tone: 'warn',
        title: (
          <>
            <b>{s.name}</b> has been running for {elapsed(run.started_at!)}
          </>
        ),
        detail: [
          `Started ${dateTime(run.started_at!)} · it may be stuck`,
          canEdit && !runStop.enabled ? runStop.offText : null,
        ]
          .filter(Boolean)
          .join(' · '),
        action:
          canEdit && run.id && runStop.enabled
            ? { label: 'Stop', onClick: () => setStopping(run.id) }
            : undefined,
        onDismiss: run.id ? () => hideStuck(run.id) : undefined,
        dismissLabel: `Dismiss “${s.name}”. A later stuck run asks again`,
        dismissHint: 'Dismiss',
      } satisfies NoteItem
    })
  const ownFailures = recipient
    ? []
    : schedules.filter(
        (s) =>
          isFailed(s.last_run?.status ?? '') &&
          !needsAttention(s) &&
          !s.last_run?.acknowledged_at &&
          !dismissed.has(runKey(s)),
      )
  const ownFailureItems: NoteItem[] = ownFailures.map((s) => {
    const run = s.last_run!
    const error = plainError(run.error_message, run.error_code)
    const aiSetup = error?.cause === 'ai_setup'
    const seeRun = () => void openRunById(run.id, s.id)
    return {
      id: `own:${s.id}`,
      tone: 'danger',
      title: (
        <>
          Your run of <b>{s.name}</b> failed
        </>
      ),
      detail: (
        <>
          {[run.started_at ? relativeAgo(run.started_at) : null, error?.text]
            .filter(Boolean)
            .join(' · ')}
          {canEdit && slug && !aiSetup ? (
            <>
              {' '}
              <ButtonInline onClick={seeRun}>See run</ButtonInline>
            </>
          ) : null}
        </>
      ),
      action:
        canEdit && slug && !aiSetup
          ? { label: 'Run again', onClick: () => runNow.mutate(s) }
          : { label: 'See run', onClick: seeRun },
      onDismiss: () => {
        focusAfterDismiss.current = true
        hide([runKey(s)], true)
      },
      dismissLabel: `Hide “${s.name}”`,
      dismissHint: 'Hide',
    } satisfies NoteItem
  })
  const items: NoteItem[] = [
    ...problems.filter(isFailure).map(problemItem),
    ...ownFailureItems,
    ...stuckItems,
    ...problems.filter((s) => !isFailure(s)).map(problemItem),
  ]
  const handledFailure = schedules.find(
    (s) =>
      isFailed(s.last_run?.status ?? '') &&
      !needsAttention(s) &&
      Boolean(s.last_run?.acknowledged_at) &&
      !dismissed.has(runKey(s)),
  )
  const latestKey = `latest:${handledFailure ? runKey(handledFailure) : status.key}`
  const fallback =
    !recipient &&
    ((status.key === 'attention' &&
      !schedules.some(needsAttention) &&
      !schedules.some((s) => isStuck(s))) ||
      (status.key === 'failed' && (handledFailure || !schedules.length)))
  if (items.length === 0 && fallback && !dismissed.has(latestKey))
    items.push({
      id: 'latest',
      tone: status.key === 'failed' ? 'danger' : 'warn',
      title: status.key === 'failed' ? 'Its last run failed' : 'A run is waiting for you',
      detail: 'The run shows what happened and what to do next.',
      action: {
        label: 'See run',
        onClick: () => void openRunById(handledFailure?.last_run?.id, handledFailure?.id),
      },
      onDismiss: () => {
        focusAfterDismiss.current = true
        hide([latestKey], true)
      },
      dismissLabel: 'Hide',
    })
  const note: NoteProps | null =
    items.length > 0 ? { items } : paused ? ownerLeftNote(agent, isAdmin) : null

  const hasNote = note !== null
  useEffect(() => {
    if (!focusAfterDismiss.current) return
    focusAfterDismiss.current = false
    if (hasNote) return
    const heading = pane.current?.querySelector<HTMLElement>('.actor-header__name')
    if (!heading) return
    heading.tabIndex = -1
    heading.focus()
  }, [hasNote, items.length])

  const lead = agent.is_default
    ? `Every chat starts here. ${brand} works with everything you can reach yourself.`
    : agent.role
  const [openGroups, setOpenGroups] = useState<ReadonlySet<ReachGroupKey>>(() => new Set())
  const toggleGroup = (key: ReachGroupKey) =>
    setOpenGroups((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  const areas = reach.data?.areas ?? []
  const everywhere = areas.length > 0 && areas.every((a) => a.open_ended)
  const reachOwner =
    (reach.data?.owner_name ?? agent.ownership.owner_name ?? '').split(' ')[0] || null
  const actsAs = recipient && !paused ? (reachOwner ?? ownerFirst) : null
  const actsHidden = reach.data?.acts_as_owner_hidden ?? 0
  const groups = reachGroups(areas, everywhere)
  const reachRows = Math.max(
    1,
    (agent.counts.knowledge > 0 ? 1 : 0) + (agent.counts.tools > 0 ? 1 : 0),
  )
  const leadOwner = reachOwner ?? ownerFirst
  const accessOf = (group: ReachGroup): string | null =>
    paused
      ? null
      : recipient
        ? (group.heading ?? sharedReachWords(group.access, leadOwner, group.areaOpen))
        : everywhere
          ? 'Everything you can reach, including:'
          : null
  const reachSections: { lead: string | null; access: string | null; groups: ReachGroup[] }[] = []
  for (const group of groups) {
    const access = accessOf(group)
    const same = reachSections.find((x) => x.access === access)
    if (same) same.groups.push(group)
    else reachSections.push({ lead: access, access, groups: [group] })
  }
  if (recipient)
    for (const section of reachSections)
      if (section.access)
        section.lead = reachLine(
          section.groups.map((g) => AREA_WORD[g.key]),
          section.access,
        )
  const renderRow = (group: ReachGroup) => {
    const open = openGroups.has(group.key)
    const shown = open ? group.items : group.items.slice(0, CHIPS)
    const more = group.items.length - shown.length
    const owner = reachOwner || 'its owner'
    const hiddenActs = group.key === 'connections' && actsAs && actsHidden > 0
    const actsNotes =
      group.key === 'connections' && actsAs
        ? [
            ...group.items.filter((item) => item.acts_as_owner && ownerBroken(item)),
            ...group.items.filter((item) => item.acts_as_owner && !ownerBroken(item)).slice(0, 1),
          ]
        : []
    return (
      <LedgerRow key={group.key} label={group.label}>
        {group.openEnded ? (
          <ResourceChip
            size="sm"
            kind={GROUP_KIND[group.key]}
            name={
              recipient && group.access === 'owner'
                ? `All you and ${owner} can both reach`
                : 'All you can reach'
            }
          />
        ) : null}
        {shown.map((item) => (
          <ResourceChip
            key={`${item.type}:${item.id ?? item.name}`}
            size="sm"
            {...reachChip(item, actsAs, connectionMarks)}
          />
        ))}
        {more > 0 || open ? (
          <ResourceChip.More
            size="sm"
            count={more}
            expanded={open}
            onClick={() => toggleGroup(group.key)}
          />
        ) : null}
        {group.hidden.map((h) => (
          <ResourceChip
            key={`hidden:${h.type}`}
            size="sm"
            kind={hiddenKind(h.type, group.key)}
            name={h.label}
            state="pending"
            stateLabel={
              hiddenActs
                ? `${pluralWord(actsHidden, 'It uses', 'They use')} ${possessive(actsAs)} account: anything changed through ${pluralWord(actsHidden, 'it', 'them')} happens under ${possessive(actsAs)} account.`
                : reachOwner
                  ? `Shared with ${reachOwner}, not with you. Ask ${reachOwner} or an admin for access.`
                  : 'Not shared with you. Ask an admin for access.'
            }
          />
        ))}
        {actsAs
          ? actsNotes.map((item) => (
              <p key={`${item.type}:${item.id ?? item.name}`} className="agent-reach__note">
                {actsAsSentence(item, actsAs)}
              </p>
            ))
          : null}
      </LedgerRow>
    )
  }
  const reachEmpty = reach.isSuccess && !reach.data.unavailable && reach.data.areas.length === 0
  const showWorksWith = !agent.is_default || !reachEmpty
  const worksWith: ReactNode = reach.isPending ? (
    <ReachPending rows={reachRows} />
  ) : reach.isError || !reach.data || reach.data.unavailable ? (
    <Muted>Not available right now.</Muted>
  ) : (
    <div className="agent-reach" data-unavailable={paused || undefined}>
      {paused ? <Muted>It can’t use any of this right now.</Muted> : null}
      {reachSections.map((section) => (
        <div key={section.access ?? 'plain'} className="agent-reach__section">
          {section.lead ? <p className="agent-reach__lead">{section.lead}</p> : null}
          <Ledger>{section.groups.map(renderRow)}</Ledger>
        </div>
      ))}
    </div>
  )
  const onlyInChat = schedules.length === 0 && agent.counts.schedules === 0
  const [openSchedules, setOpenSchedules] = useState<ReadonlySet<string>>(() => new Set())
  const onlySchedule = schedules.length === 1 ? schedules[0]!.id : undefined
  const autoOpen = schedules.some((s) => s.id === focusSchedule) ? focusSchedule : onlySchedule
  useEffect(() => {
    if (!autoOpen) return
    setOpenSchedules((prev) => (prev.has(autoOpen) ? prev : new Set(prev).add(autoOpen)))
  }, [autoOpen])
  const toggleSchedule = (id: string) =>
    setOpenSchedules((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })

  const scheduleItems: ActivityItem[] = sortSchedules(schedules).map((s) => {
    const edit = `${builderHref(agent)}&section=schedules&schedule=${encodeURIComponent(s.id)}`
    const health = scheduleHealth(s)
    const live = health.tone === 'running' || health.tone === 'stuck'
    return {
      ...scheduleBase(s),
      actions:
        canEdit && slug
          ? s.enabled
            ? live
              ? undefined
              : [
                  {
                    label: 'Run now',
                    onClick: () => runNow.mutate(s),
                    disabled: runNow.isPending && runNow.variables?.id === s.id,
                  },
                ]
            : [{ label: 'Resume', onClick: () => toggle.mutate(s), disabled: toggle.isPending }]
          : undefined,
      quietActions: s.enabled,
      menu: canEdit
        ? [
            ...(s.enabled && !live ? [{ label: 'Run now', onSelect: () => runNow.mutate(s) }] : []),
            ...(s.enabled
              ? [{ label: 'Pause', onSelect: () => toggle.mutate(s), disabled: toggle.isPending }]
              : []),
            { label: 'Edit schedule', href: edit },
            {
              label: 'All its runs',
              onSelect: () => setDrawer({ mode: 'history', filter: { source: [s.name] } }),
            },
          ]
        : undefined,
      menuLabel: `More for ${s.name}`,
      current: s.id === focusSchedule,
      open: openSchedules.has(s.id),
      onToggle: () => toggleSchedule(s.id),
      panel: (
        <RecentRuns
          client={client}
          slug={slug}
          filter={{ triggerRef: s.id }}
          total={s.run_count}
          onOpen={openRunIn}
          onAll={() => setDrawer({ mode: 'history', filter: { source: [s.name] } })}
        />
      ),
    } satisfies ActivityItem
  })

  const chatRuns = useQuery({
    queryKey: ['agent-runs', slug, 'recent', 'chat'],
    queryFn: () => client.runs(slug, undefined, { triggerKind: 'chat', limit: RECENT }),
    enabled: hasRuns && !recipient,
    retry: false,
  })
  const myRuns = useQuery({
    queryKey: ['agent-runs', slug, 'recent', 'mine'],
    queryFn: () => client.runs(slug, undefined, { mine: true, limit: RECENT }),
    enabled: hasRuns && recipient,
    retry: false,
  })
  const myChatRuns = recipient ? (myRuns.data?.data ?? []) : (chatRuns.data?.data ?? [])
  const chatLast = myChatRuns[0]
  const chatItem: ActivityItem[] =
    chatLast && !recipient
      ? [
          {
            id: 'chats',
            tone: runStatus(chatLast.status, chatLast.report_kind, chatLast.end_reason).tone,
            title: 'From chats',
            context: 'Runs people started in a chat',
            outcome: <b>{runLabel(chatLast.status, chatLast.report_kind, chatLast.end_reason)}</b>,
            outcomeDetail: chatLast.started_at ? relativeAgo(chatLast.started_at) : undefined,
            open: openSchedules.has('chats'),
            onToggle: () => toggleSchedule('chats'),
            panel: (
              <RecentRuns
                client={client}
                slug={slug}
                filter={{ triggerKind: 'chat' }}
                onOpen={openRunIn}
                onAll={() => setDrawer({ mode: 'history', filter: { source: ['From a chat'] } })}
              />
            ),
          },
        ]
      : []
  const recipientBody: ReactNode = (
    <div className="agent-detail__runs">
      {agent.counts.schedules > 0 ? (
        <Muted>
          It runs on{' '}
          {agent.counts.schedules === 1 ? 'a schedule' : `${agent.counts.schedules} schedules`}{' '}
          {ownerFirst} set up.
        </Muted>
      ) : (
        <Muted>It runs only when someone chats with it.</Muted>
      )}
      {chatLast ? (
        <RecentRuns
          client={client}
          slug={slug}
          filter={{ mine: true }}
          mineOnly
          titleOf={(r) =>
            r.status === 'needs_input'
              ? `Asked ${ownerFirst} something`
              : runLabel(r.status, r.report_kind, r.end_reason)
          }
          onOpen={openRunIn}
          onAll={() => setDrawer({ mode: 'history', filter: {} })}
        />
      ) : null}
    </div>
  )
  const schedulesBody: ReactNode = recipient ? (
    recipientBody
  ) : schedulesPending ? (
    <StateView state="loading" message="Loading its schedules…" />
  ) : schedulesFailed ? (
    <Muted>
      Couldn’t load schedules ·{' '}
      <ButtonInline onClick={() => void ownSchedules.refetch()}>Try again</ButtonInline>
    </Muted>
  ) : schedules.length > 0 || chatItem.length > 0 ? (
    <ActivityList
      label={`Schedules of ${name}`}
      layout="table"
      columns={['Schedule', 'Last run', 'Next run']}
      items={[...scheduleItems, ...chatItem]}
    />
  ) : (
    <Muted>It runs only when someone chats with it.</Muted>
  )

  const showSchedules =
    !agent.is_default && !paused && !draft && (canEdit || !onlyInChat || myChatRuns.length > 0)
  const {
    everyone: accessEveryone,
    groups: accessGroups,
    pending: pendingGroups,
  } = agentAccess(agent)
  const ownerName = agent.ownership.owner_name

  const shareSummary =
    agent.is_default || agent.personal_agent
      ? null
      : recipient
        ? accessEveryone
          ? 'Shared with everyone'
          : accessGroups.length
            ? `Shared with you via ${accessGroups.join(', ')}`
            : 'Shared with you'
        : draft
          ? STATUS_WORDS.draft
          : accessEveryone
            ? 'Shared with everyone'
            : accessGroups.length
              ? `Shared with ${accessGroups.join(', ')}`
              : SHARING_LABEL.private
  const pendingCount =
    !recipient && pendingGroups.length > 0
      ? `${pendingGroups.length} ${SHARING_PENDING.toLowerCase()}`
      : null
  const scheduleCount =
    !recipient && !agent.is_default && agent.counts.schedules > 0
      ? pluralize(agent.counts.schedules, 'schedule')
      : null
  const ownerWords = agent.is_default
    ? ['Built in', 'Yours']
    : recipient
      ? [ownerName ? possessive(ownerName) : 'Shared with you', draft ? STATUS_WORDS.draft : null]
      : [agent.personal_agent ? 'Your personal agent' : 'Yours']
  const meta = [...ownerWords, shareSummary, pendingCount, scheduleCount].filter(
    (part): part is string => Boolean(part),
  )
  const healthy = status.tone === 'ready' || status.tone === 'draft'
  const live = !draft && !paused
  const computer = useAgentComputer(agent.id)

  const sectionHead = (
    label: string,
    actions: { label: string; onClick?: () => void; href?: string }[],
  ) => <SectionHead label={label} actions={actions} />
  const sparse = (words: string, action?: { label: string; href: string }) => (
    <p className="agent-detail__sparse">
      {words}
      {action ? (
        <>
          <Dot />
          <ButtonInline variant="link-reverse" asChild>
            <AppLink href={action.href}>{action.label}</AppLink>
          </ButtonInline>
        </>
      ) : null}
    </p>
  )
  const addSchedule = canEdit && !draft ? `${builderHref(agent)}&section=schedules` : undefined
  const history = hasRuns ? () => setDrawer({ mode: 'history', filter: {} }) : undefined
  const historyAction = history ? [{ label: 'History', onClick: history }] : []
  const ownerSparse =
    !recipient &&
    !schedulesFailed &&
    !schedulesPending &&
    schedules.length === 0 &&
    chatItem.length === 0
  const schedulesSection: ReactNode = !showSchedules ? null : ownerSparse ? (
    sparse('No schedules', addSchedule ? { label: 'Add schedule', href: addSchedule } : undefined)
  ) : (
    <section
      className="agent-detail__section"
      data-section="schedules"
      aria-label={recipient ? 'Runs' : 'Schedules'}
    >
      {sectionHead(
        recipient ? 'Runs' : 'Schedules',
        recipient
          ? historyAction
          : [...(addSchedule ? [{ label: 'Add', href: addSchedule }] : []), ...historyAction],
      )}
      {schedulesBody}
    </section>
  )
  const worksSection: ReactNode = !showWorksWith ? null : reachEmpty ? (
    canBuild ? (
      sparse('Works with nothing yet', {
        label: 'Attach data or skills',
        href: builderHref(agent),
      })
    ) : (
      sparse('Works with nothing attached')
    )
  ) : (
    <section className="agent-detail__section" aria-label="Works with">
      {sectionHead('Works with', [])}
      {worksWith}
    </section>
  )
  const accessSection: ReactNode = agent.is_default ? null : (
    <section className="agent-detail__section" aria-label="Who can use it">
      {sectionHead(
        'Who can use it',
        onShare
          ? [
              {
                label: 'Share…',
                onClick: onShare,
              },
            ]
          : [],
      )}
      <AgentAccess agent={agent} />
    </section>
  )

  return (
    <div ref={pane} className="agent-detail" data-pane="detail" aria-label={name} tabIndex={-1}>
      {fullScreen ? (
        <div className="agent-detail__back">
          <Button variant="invisible" size="small" onClick={onClose}>
            <ChevronLeftIcon aria-hidden size={18} />
            Agents
          </Button>
        </div>
      ) : null}
      <div ref={scroller} className="agent-detail__scroll">
        <div className="agent-detail__col">
          <ActorHeader
            face={
              lookNext ? (
                <span ref={life.ref} className={life.className}>
                  <AgentAvatar
                    seed={agent.id}
                    kind={agent.is_default ? 'default' : paused ? 'gone' : 'named'}
                    size={56}
                    state={faceState(status)}
                    awake
                    track
                    glow={live}
                    flat={!live}
                    outline={draft && !paused}
                    look={agent.avatar}
                  />
                </span>
              ) : (
                <AgentAvatar
                  seed={agent.id}
                  kind={agent.is_default ? 'default' : paused ? 'gone' : 'named'}
                  size={56}
                  state={status.avatar}
                  awake
                  track
                  glow={live}
                  flat={!live}
                  outline={draft && !paused}
                  look={agent.avatar}
                />
              )
            }
            glow={live}
            name={name}
            status={
              healthy ? undefined : { tone: status.tone, label: agentStatusLabel(agent, status) }
            }
            meta={meta}
            secondaryAction={
              canBuild && draft ? (
                <Button variant="secondary" asChild>
                  <AppLink href={builderHref(agent)}>Edit</AppLink>
                </Button>
              ) : undefined
            }
            primaryAction={
              canChat && chat && !paused && !(draft && !recipient) ? (
                <Button asChild>
                  <AppLink href={chat}>
                    <MessageSquarePlus aria-hidden size={16} />
                    Start a conversation
                  </AppLink>
                </Button>
              ) : undefined
            }
            menu={[
              ...(canBuild && !draft ? [{ label: 'Edit', href: builderHref(agent) }] : []),
              ...(canBuild && canChangeLook(agent)
                ? [{ label: 'Change look…', onSelect: () => openLook(agent) }]
                : []),
              ...menuItems,
            ]}
            menuLabel={`Actions for ${name}`}
          />
          <div className="agent-detail__lead">
            {lead ? (
              <p className="agent-detail__lead-text">{lead}</p>
            ) : (
              <Muted>
                No description yet
                {canBuild ? (
                  <>
                    <Dot />
                    <ButtonInline variant="link-reverse" asChild>
                      <AppLink href={builderHref(agent)}>Add one</AppLink>
                    </ButtonInline>
                  </>
                ) : null}
              </Muted>
            )}
            {draft && recipient ? (
              <Muted>{ownerFirst} is still building it, so answers may change.</Muted>
            ) : null}
            {computer && !recipient ? <RunsOn computer={computer} /> : null}
          </div>
          {note ? (
            <div className="agent-detail__note">
              <Note {...note} />
            </div>
          ) : null}
          {lookDialog}
          {schedulesSection}
          {worksSection}
          {accessSection}
        </div>
      </div>
      <RunDrawer
        view={drawer}
        onView={(next) => (next ? setDrawerState(next) : setDrawer(null))}
        agent={agent}
        brand={brand}
        slug={slug}
        client={client}
        schedules={schedules}
        canEdit={canEdit}
        isAdmin={isAdmin}
        recipient={recipient}
        ownerName={ownerFirst}
        escapeLocked={stopping !== null}
        onDialogHost={setDrawerHost}
        onRetry={(sched) => runNow.mutate(sched)}
        onStop={(runId) => setStopping(runId)}
        onClose={() => setDrawer(null)}
      />
      {stopping ? (
        <DialogHost host={drawer ? drawerHost : null}>
          <ConfirmAction
            open
            title="Stop this run?"
            body="It ends at its next safe point."
            confirmLabel="Stop run"
            busy={stop.isPending}
            onCancel={() => setStopping(null)}
            onConfirm={() => {
              stop.mutate(stopping)
              setStopping(null)
            }}
          />
        </DialogHost>
      ) : null}
    </div>
  )
}
