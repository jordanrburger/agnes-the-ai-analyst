import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import { AppLink, ListRow, LoadFailed, StatusMark, Timestamp, relativeAgo } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { LandingList, LandingSection, LandingSkeletonRows } from '../../patterns/LandingPage'
import { InlineAnswer, ResolveRow } from '../../patterns/Resolve'
import { SectionFailed } from '../../patterns/SectionEmpty'
import { SidePanel, SidePanelSection } from '../../patterns/SidePanel'
import { decisionsApi } from '../decisions/api'
import { connectionsHref, usePluginsDestination } from '../library-classic/switch'
import { decideRequestPath, decisionRequestsApi } from '../decisions/requests'
import { InboxMark } from '../notifications/InboxMark'
import { kindLabel } from '../notifications/kinds'
import {
  BLOCKS_CLOSE_WORD,
  amountsLine,
  flagAction,
  thingLine,
  type AgentFlag,
} from '../notifications/panels/agentFlagModel'
import { AgentFlagPanel } from '../notifications/panels/AgentFlagPanel'
import { useAgentFlag, useOpenAgentFlags } from '../notifications/panels/useAgentFlag'
import { bodyParts } from '../notifications/panels/panelFor'
import { NotificationResolve } from '../notifications/ResolveActions'
import { inlineKind, useInboxResolve, type InboxResolve } from '../notifications/useInboxResolve'
import { dayItemText, upcomingItems, type DayGroup, type DayItem } from './dayModel'
import { taskFact } from './rowFacts'
import { NeedItemRow } from './YourDay'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { McpIcon } from '../mcp-sources/McpIcon'
import { TellSomeone, adminMessage } from './TellSomeone'
import { lastShape, useRememberShape } from './lastShape'
import { buildDigest, type DigestLine } from './digest'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentIndexRow } from '../agents-list/model'
import { WEEK_RUNS_KEY, lastWeekStart, weekDots, weekLanes, weekStart, type WeekDot } from './week'
import { WeekOfWork } from './WeekOfWork'
import { inboxKind, needsYouTrack } from './homeEvents'
import { entryCount, entryItems, groupWaiting, type WaitingEntry } from './flagGroups'
import { AgentFlagsCard, CloseCard } from './FlagCards'
import { currentBrand, useBrand } from '../../brand'

export const NEEDS_SHOWN = 5
export const TODAY_SHOWN = 5
const WEEK_REFRESH_MS = 60_000
const WEEK_RUN_LIMIT = 200
export const UP_NEXT_ID = 'home-up-next'
export const WAITING_ID = 'home-waiting'
export const TODAY_ID = 'home-today'

export type Tier = 'needs' | 'today' | 'workspace' | 'tools'

type InboxDay = Extract<DayItem, { kind: 'inbox' }>
type AgentDay = Extract<DayItem, { kind: 'agent' }>

const TITLE_PREFIX = /^(a decision is needed|confirm a decision recorded in your name)\s*:\s*/i

export const plainTitle = (title: string) => {
  const stripped = title.replace(TITLE_PREFIX, '')
  return stripped.charAt(0).toUpperCase() + stripped.slice(1)
}

const ADMIN_REASON = 'You are an admin on this instance'

const ROLE_KINDS: ReadonlySet<string> = new Set([
  'admin_queue',
  'connection_access_request',
  'corporate_memory_pending',
  'sharepoint_crawl_overdue',
  'service_account_token_expiry',
  'service_problem',
  'telemetry_identities_unowned',
  'disk_guard_waiting',
])

export const isWorkspaceItem = (item: DayItem) =>
  item.kind === 'signal' ||
  (item.kind === 'inbox' &&
    (!!item.item.upkeep || ROLE_KINDS.has(item.item.kind) || item.item.reason === ADMIN_REASON))

export type WorkspaceArea = 'data' | 'agents' | 'access' | 'content'

export const WORKSPACE_AREAS: readonly { area: WorkspaceArea; title: string; href: string }[] = [
  { area: 'data', title: 'Data and connections', href: '/admin/data-sources' },
  { area: 'agents', title: 'Agents and tools', href: '/admin/agents' },
  { area: 'access', title: 'People and access', href: '/admin/access' },
  { area: 'content', title: 'Store and knowledge', href: '/admin/improvement' },
]

const DATA_KINDS: ReadonlySet<string> = new Set([
  'sharepoint_crawl_overdue',
  'service_account_token_expiry',
  'service_problem',
  'telemetry_identities_unowned',
  'disk_guard_waiting',
])

const DATA_HREFS = [
  '/admin/data-sources',
  '/admin/sync',
  '/admin/tables',
  '/admin/semantic-layer',
  '/admin/marketplaces',
  '/admin/artifacts',
  '/admin/telemetry',
]
const ACCESS_HREFS = ['/admin/access', '/admin/directory', '/admin/agents/requests']

export function workspaceArea(item: DayItem): WorkspaceArea {
  if (item.kind === 'agent') return 'agents'
  if (item.kind === 'signal') {
    const href = item.signal.href ?? ''
    if (item.signal.key.includes('public')) return 'access'
    if (ACCESS_HREFS.some((prefix) => href.startsWith(prefix))) return 'access'
    if (DATA_HREFS.some((prefix) => href.startsWith(prefix))) return 'data'
    if (href.startsWith('/admin/agents')) return 'agents'
    return 'content'
  }
  if (item.kind !== 'inbox') return 'content'
  const { kind, target_type: target } = item.item
  if (DATA_KINDS.has(kind)) return 'data'
  if (kind === 'connection_access_request' || target === 'agent_share_requests') return 'access'
  return 'content'
}

export const forWorkspace = (item: DayItem, isAdmin: boolean) =>
  isWorkspaceItem(item) || (isAdmin && item.kind === 'agent' && !item.agent.mine && !!item.adminFix)

const isFinding = (item: DayItem) =>
  item.kind === 'inbox' && item.item.kind === 'monitoring_finding'

const STALE_ASK_MS = 7 * 24 * 60 * 60 * 1000

const AGENT_ASKS: Readonly<Record<string, string>> = {
  Answer: 'has a question for you',
  Reconnect: 'needs you to sign in again',
  Connect: 'needs a connection',
  'Allow tool': 'needs a tool allowed',
  'Raise budget': 'needs a bigger run budget',
}

export const runOnly = (item: DayItem) =>
  item.kind === 'agent' && !(item.action.label in AGENT_ASKS)

function agentNeed(item: AgentDay, now: Date): AgentDay {
  const when = item.at ? relativeAgo(item.at, now) : ''
  return {
    ...item,
    title: `${item.title} ${AGENT_ASKS[item.action.label] ?? 'needs your help'}`,
    context: [item.context, when].filter(Boolean).join(' · '),
  }
}

function needRank(item: DayItem, now: Date): number {
  if (item.kind === 'task') return taskFact(item, now)?.kind === 'overdue' ? 1 : 2
  return 0
}

const askedAt = (item: DayItem) => {
  const at = 'at' in item && typeof item.at === 'string' ? Date.parse(item.at) : NaN
  return Number.isNaN(at) ? Number.POSITIVE_INFINITY : at
}

function dueNow(item: DayItem, now: Date) {
  if (item.kind !== 'task') return false
  const kind = taskFact(item, now)?.kind
  return kind === 'overdue' || kind === 'due-today'
}

const ready = (group: DayGroup | undefined) => (group?.state === 'ready' ? group.items : [])

export const adminOnly = (item: DayItem, isAdmin: boolean) =>
  !isAdmin && item.kind === 'agent' && !!item.adminFix

export function triage({
  needs,
  meetings,
  tasks,
  now,
  isAdmin = true,
  inDone,
  blocksClose,
}: {
  needs: DayGroup
  meetings?: DayGroup
  tasks?: DayGroup
  now: Date
  isAdmin?: boolean
  inDone?: ReadonlySet<string>
  /** An open agent flag that blocks the close goes first, ahead of everything else that waits on you. */
  blocksClose?: (item: DayItem) => boolean
}): Record<Tier | 'adminWait', DayItem[]> {
  const elsewhere = (item: DayItem) =>
    item.kind === 'agent' &&
    !adminOnly(item, isAdmin) &&
    runOnly(item) &&
    (!!inDone?.has(item.agent.id) ||
      (!isAdmin && item.agent.stuck && !item.agent.failed && !item.urgent))
  const mine = ready(needs).filter(
    (item) => !isFinding(item) && !forWorkspace(item, isAdmin) && !elsewhere(item),
  )
  return {
    needs: mine
      .filter((item) => !adminOnly(item, isAdmin))
      .map((item, index) => ({ item, index }))
      .sort(
        (a, b) =>
          Number(!!blocksClose?.(b.item)) - Number(!!blocksClose?.(a.item)) ||
          askedAt(a.item) - askedAt(b.item) ||
          a.index - b.index,
      )
      .map(({ item }) => item),
    tools: ready(tasks)
      .filter((item) => dueNow(item, now))
      .map((item, index) => ({ item, index }))
      .sort((a, b) => needRank(a.item, now) - needRank(b.item, now) || a.index - b.index)
      .map(({ item }) => item),
    adminWait: mine.filter((item) => adminOnly(item, isAdmin)),
    today: upcomingItems(ready(meetings), now),
    workspace: isAdmin
      ? ready(needs)
          .filter((item) => forWorkspace(item, isAdmin))
          .sort((a, b) => askedAt(a) - askedAt(b))
      : [],
  }
}

function whyLine(day: InboxDay): string {
  const { event, details } = bodyParts(day.item.body)
  return [event, ...details].filter(Boolean).join(' · ') || kindLabel(day.item)
}

const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

const BYLINE_KIND: Readonly<Record<string, string>> = {
  decision_confirmation_requested: 'Decision to confirm',
}

const bylineKind = (item: InboxDay['item']) => BYLINE_KIND[item.kind] ?? kindLabel(item)

function Waited({ at, now }: { at?: string; now: Date }) {
  const time = at ? Date.parse(at) : NaN
  if (Number.isNaN(time)) return null
  const waited = now.getTime() - time
  const when = <Timestamp value={at as string} mode="relative" focusable={false} />
  if (waited < STALE_ASK_MS) return when
  return <span className="ask-row__old">{when}</span>
}

function Byline({
  parts,
  at,
  now,
}: {
  parts: (string | null | undefined)[]
  at?: string
  now: Date
}) {
  const words = parts.filter(Boolean).join(' · ')
  const when = <Waited at={at} now={now} />
  return (
    <>
      {words}
      {words && at ? ' · ' : null}
      {when}
    </>
  )
}

function agentWhose(agent: AgentDay['agent']): string {
  if (agent.mine) return 'Your agent'
  const owner = agent.ownership.owner_name
  return owner ? `${owner}’s agent` : 'An agent'
}

function agentAsk(item: AgentDay, now: Date) {
  return {
    byline: <Byline parts={[item.agent.name, agentWhose(item.agent)]} at={item.at} now={now} />,
    title: capital(AGENT_ASKS[item.action.label] ?? 'needs your help'),
    note: item.context,
  }
}

function taskAsk(item: Extract<DayItem, { kind: 'task' }>, now: Date) {
  const fact = taskFact(item, now)
  const late = fact?.kind === 'overdue'
  return {
    byline: (
      <>
        {item.key}
        {item.key && fact ? ' · ' : null}
        {fact && (late ? <span className="ask-row__old">{fact.label}</span> : fact.label)}
      </>
    ),
  }
}

function flagNote(flag: AgentFlag): string | undefined {
  return [thingLine(flag), amountsLine(flag)].filter(Boolean).join(' · ') || undefined
}

function inboxNote(day: InboxDay): string {
  const context = day.context ?? whyLine(day)
  return context && context !== kindLabel(day.item) ? context : day.item.reason
}

function InboxRow({
  api,
  day,
  now,
  resolve,
  onOpen,
  answerHere,
  needsYou,
}: {
  api: ApiClient
  needsYou: boolean
  day: InboxDay
  now: Date
  resolve: InboxResolve
  onOpen: (day: InboxDay) => void
  answerHere: boolean
}) {
  const { item } = day
  const inline = inlineKind(item)
  const flag = useAgentFlag(api, item.kind === 'agent_flag' ? (item.target_id ?? null) : null).data
  const action = flag ? (flagAction(flag)?.label ?? day.action.label) : day.action.label
  const track = needsYou ? needsYouTrack(inboxKind(item.kind)) : {}
  const flagHref = flag ? (flagAction(flag)?.href ?? null) : null
  return (
    <ResolveRow leaving={resolve.leaving.has(item.id)}>
      <span data-need={item.id} hidden />
      <ListRow
        {...track}
        onClick={() => onOpen(day)}
        aria-haspopup="dialog"
        mark={<InboxMark kind={item.kind} targetType={item.target_type} size={28} />}
        byline={
          flag ? (
            <>
              <Byline parts={[flag.agent.name]} at={day.at} now={now} />
              {flag.blocks_close ? (
                <>
                  {' · '}
                  <StatusMark tone="needs-you" label={BLOCKS_CLOSE_WORD} size="sm" />
                </>
              ) : null}
            </>
          ) : (
            <Byline parts={[bylineKind(item)]} at={day.at} now={now} />
          )
        }
        title={day.title}
        note={flag ? flagNote(flag) : inboxNote(day)}
        tooltip={item.reason}
        clamp={2}
        action={
          inline ? (
            <NotificationResolve api={api} item={item} resolve={resolve} />
          ) : flagHref ? (
            // A flag's own action ("Show in Income statement") goes where it says; the row opens the details.
            <Button {...track} variant="secondary" size="small" asChild>
              <AppLink href={flagHref} aria-label={`${action}: ${day.title}`}>
                {action}
              </AppLink>
            </Button>
          ) : (
            <Button
              {...track}
              type="button"
              variant="secondary"
              size="small"
              aria-label={`${action}: ${day.title}`}
              onClick={() => onOpen(day)}
            >
              {action}
            </Button>
          )
        }
      />
      {answerHere && resolve.answering === item.id && (
        <div className="up-next__answer">
          <InlineAnswer
            label={`Answer: ${day.title}`}
            busy={resolve.busy.has(item.id)}
            onSend={(text) => resolve.answer(item, text)}
            onCancel={() => resolve.setAnswering(null)}
          />
        </div>
      )}
    </ResolveRow>
  )
}

function AgentMark({ agent, size = 28 }: { agent: AgentDay['agent']; size?: number }) {
  return (
    <AgentAvatar
      seed={agent.id}
      size={size}
      kind={agent.is_default ? 'default' : 'named'}
      look={agent.avatar}
    />
  )
}

function Rows({
  api,
  items,
  now,
  label,
  resolve,
  onOpen,
  answerHere,
  needsYou,
}: {
  api: ApiClient
  items: DayItem[]
  now: Date
  label: string
  needsYou: boolean
  resolve: InboxResolve
  onOpen: (day: InboxDay) => void
  answerHere: boolean
}) {
  return (
    <LandingList
      label={label}
      items={items}
      itemKey={(item) => item.id}
      search={{ text: dayItemText, noun: { one: 'item', other: 'items' } }}
    >
      {(item) => {
        if (item.kind === 'inbox')
          return (
            <InboxRow
              key={item.id}
              api={api}
              day={item}
              now={now}
              resolve={resolve}
              onOpen={onOpen}
              answerHere={answerHere}
              needsYou={needsYou}
            />
          )
        const ask =
          item.kind === 'agent'
            ? agentAsk(item, now)
            : item.kind === 'task'
              ? taskAsk(item, now)
              : item.kind === 'signal'
                ? {
                    byline: <Byline parts={['Admin overview']} at={item.at} now={now} />,
                    note: item.context,
                  }
                : undefined
        return (
          <NeedItemRow
            key={item.id}
            item={item}
            now={now}
            opensRow
            dense
            ask={ask}
            needsYou={needsYou}
          />
        )
      }}
    </LandingList>
  )
}

function AdminWait({
  items,
  now,
  onAsk,
}: {
  items: AgentDay[]
  now: Date
  onAsk: (item: AgentDay) => void
}) {
  if (items.length === 0) return null
  return (
    <div className="ask-row__admin-wait">
      {items.map((item) => {
        const need = agentNeed(item, now)
        return (
          <p key={item.id}>
            <span>
              <strong>You’re waiting on an admin:</strong> {need.title}.
            </span>{' '}
            <Button
              type="button"
              variant="invisible"
              size="small"
              aria-label={`Ask an admin about ${need.title}`}
              onClick={() => onAsk(need)}
            >
              Ask an admin
            </Button>
          </p>
        )
      })}
    </div>
  )
}

function DecisionDetails({ api, requestId }: { api: ApiClient; requestId: string }) {
  const request = useQuery({
    queryKey: ['decision-requests', 'detail', requestId],
    queryFn: () => decisionRequestsApi(api).detail(requestId),
  })
  if (request.isPending) return <LandingSkeletonRows rows={2} />
  if (request.isError) return <LoadFailed what="this request" query={request} />
  if (!request.data) return null
  const row = request.data
  return (
    <div className="tw:flex tw:flex-col tw:gap-8 tw:pt-4">
      <SidePanelSection title="The question">
        <p className="up-next__panel-text">{row.question}</p>
        {row.context && <p className="up-next__panel-meta">{row.context}</p>}
      </SidePanelSection>
      <SidePanelSection title="Who is involved">
        <p className="up-next__panel-meta">
          {[
            row.requested_by_name && `Asked by ${row.requested_by_name}`,
            row.decider_names.length > 0 && `Decided by ${row.decider_names.join(', ')}`,
            row.domain_name,
            row.votes > 1 && `${pluralize(row.votes, 'person', 'people')} want an answer`,
          ]
            .filter(Boolean)
            .join(' · ')}
        </p>
      </SidePanelSection>
    </div>
  )
}

const DECISION_REQUEST = 'decision_request_routed'

function ConfirmDetails({
  api,
  decisionId,
  fallback,
}: {
  api: ApiClient
  decisionId: string
  fallback: ReactNode
}) {
  const brand = useBrand()
  const decision = useQuery({
    queryKey: ['decisions', 'detail', decisionId],
    queryFn: () => decisionsApi(api).detail(decisionId),
  })
  if (decision.isPending) return <LandingSkeletonRows rows={3} />
  if (decision.isError || !decision.data) return fallback
  const row = decision.data
  return (
    <div className="tw:flex tw:flex-col tw:gap-8 tw:pt-4">
      <SidePanelSection title="The decision">
        <p className="up-next__panel-text">{row.statement}</p>
        {row.rationale && <p className="up-next__panel-meta">Why: {row.rationale}</p>}
      </SidePanelSection>
      <SidePanelSection title="Where it came from">
        <p className="up-next__panel-meta">
          {[
            'Recorded as your decision',
            row.domain_name,
            row.supersedes && `Replaces “${row.supersedes.title}”`,
          ]
            .filter(Boolean)
            .join(' · ')}
        </p>
      </SidePanelSection>
      <SidePanelSection title="If you confirm">
        <p className="up-next__panel-text">
          {brand.full} and your agents treat this as settled
          {row.domain_name ? ` and use it in answers about ${row.domain_name}` : ''}. You can retire
          or replace it later from Decisions.
        </p>
      </SidePanelSection>
    </div>
  )
}

function NeedPanel({
  api,
  day,
  resolve,
  onClose,
}: {
  api: ApiClient
  day: InboxDay | null
  resolve: InboxResolve
  onClose: () => void
}) {
  const item = day?.item
  const inline = item ? inlineKind(item) : null
  const parts = bodyParts(item?.body)
  const requestId = item?.kind === DECISION_REQUEST ? item.target_id : null
  const decisionId = item && inline === 'confirm' ? item.target_id : null
  const primary = requestId ? decideRequestPath(requestId) : item?.url || day?.action.href
  const flagId = item?.kind === 'agent_flag' ? (item.target_id ?? null) : null
  const details =
    day && item ? (
      <div className="tw:flex tw:flex-col tw:gap-8 tw:pt-4">
        <SidePanelSection title="What it is">
          <p className="up-next__panel-text">{parts.event || day.context || kindLabel(item)}</p>
          {parts.details.length > 0 && (
            <p className="up-next__panel-meta">{parts.details.join(' · ')}</p>
          )}
        </SidePanelSection>
        {resolve.answering === item.id && (
          <SidePanelSection title="Your answer">
            <InlineAnswer
              label={`Answer: ${day.title}`}
              busy={resolve.busy.has(item.id)}
              onSend={(text) => resolve.answer(item, text)}
              onCancel={() => resolve.setAnswering(null)}
            />
          </SidePanelSection>
        )}
      </div>
    ) : null
  return (
    <SidePanel
      open={!!day}
      onOpenChange={(open) => !open && onClose()}
      title={day?.title ?? ''}
      lead={
        item ? <InboxMark kind={item.kind} targetType={item.target_type} size={32} /> : undefined
      }
      subtitle={
        item ? (
          <>
            {kindLabel(item)}
            {day?.at ? (
              <>
                {' · '}
                <Timestamp value={day.at} mode="relative" focusable={false} />
              </>
            ) : null}
          </>
        ) : undefined
      }
      footer={
        day && item && flagId ? (
          <span className="up-next__panel-actions">
            <Button asChild variant="invisible" size="small">
              <AppLink href={day.action.href}>Open in Inbox</AppLink>
            </Button>
          </span>
        ) : day && item ? (
          <span className="up-next__panel-actions">
            {inline ? (
              <NotificationResolve api={api} item={item} resolve={resolve} />
            ) : (
              <Button asChild variant="primary" size="small">
                <AppLink href={primary ?? day.action.href}>{day.action.label}</AppLink>
              </Button>
            )}
            {(inline || primary !== day.action.href) && (
              <Button asChild variant="invisible" size="small">
                <AppLink href={day.action.href}>Open in Inbox</AppLink>
              </Button>
            )}
          </span>
        ) : undefined
      }
    >
      {day && item && requestId && <DecisionDetails api={api} requestId={requestId} />}
      {day && item && decisionId && (
        <ConfirmDetails api={api} decisionId={decisionId} fallback={details} />
      )}
      {day && item && flagId && (
        <AgentFlagPanel
          api={api}
          item={item}
          flagId={flagId}
          now={new Date()}
          onOpenPage={(_item, href) => window.location.assign(href)}
          onMarkRead={() => undefined}
        />
      )}
      {day && item && !flagId && !requestId && !decisionId && details}
    </SidePanel>
  )
}

function Drawer({
  open,
  onClose,
  title,
  count,
  from = 0,
  children,
}: {
  open: boolean
  onClose: () => void
  title: string
  count: number
  from?: number
  children: ReactNode
}) {
  const body = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open || from <= 0) return
    const frame = requestAnimationFrame(() => {
      const rows = body.current?.querySelectorAll<HTMLElement>('[role="list"] > *')
      const row = rows?.[from]
      row?.scrollIntoView({ block: 'start' })
      row?.querySelector<HTMLElement>('.list-row__main, a, button')?.focus({ preventScroll: true })
    })
    return () => cancelAnimationFrame(frame)
  }, [open, from])
  return (
    <SidePanel
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title={title}
      subtitle={pluralize(count, 'item')}
    >
      <div ref={body}>{children}</div>
    </SidePanel>
  )
}

function focusNext(id: string) {
  const marks = [...document.querySelectorAll<HTMLElement>('[data-triage] [data-need]')]
  const index = marks.findIndex((mark) => mark.dataset.need === id)
  if (index < 0) return
  const target = marks[index + 1] ?? marks[index - 1]
  target?.parentElement?.querySelector<HTMLElement>('.list-row__main')?.focus()
}

const WEEK_FAILED = { failed: true } as const

interface WeekWork {
  lines: DigestLine[]
  dots: WeekDot[]
  truncated: boolean
  start: Date
  lastWeek: boolean
}

function useWeekWork(
  api: ApiClient,
  now: Date,
  agents: AgentIndexRow[] | null | undefined,
  schedules: ScheduleRow[] | null | undefined,
): WeekWork | typeof WEEK_FAILED | null | undefined {
  const since = lastWeekStart(now).toISOString()
  const query = useQuery({
    queryKey: [WEEK_RUNS_KEY, since],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/agent-runs/recent', {
          params: { query: { since, limit: WEEK_RUN_LIMIT } },
        }),
      ),
    retry: false,
    refetchInterval: (current) =>
      current.state.error instanceof ApiError && [404, 501].includes(current.state.error.status)
        ? false
        : WEEK_REFRESH_MS,
  })
  if (query.isPending) return undefined
  if (query.isError)
    return query.error instanceof ApiError && [404, 501].includes(query.error.status)
      ? null
      : WEEK_FAILED
  const lines = buildDigest(query.data.data, agents, schedules, true, true).lines
  const thisWeek = weekDots(lines, schedules, now)
  const quiet = !thisWeek.some((dot) => dot.mark !== 'next')
  const start = quiet ? lastWeekStart(now) : weekStart(now)
  const dots = quiet ? weekDots(lines, schedules, now, start) : thisWeek
  return {
    lines,
    dots,
    truncated: query.data.data.length >= WEEK_RUN_LIMIT,
    start,
    lastWeek: quiet && dots.length > 0,
  }
}

interface TriageState {
  now: Date
  weekFailed: boolean
  doneShown: boolean
  week: WeekWork | null | undefined
  agents: AgentIndexRow[] | null | undefined
  schedules: ScheduleRow[] | null | undefined
  isAdmin: boolean
  pending: boolean
  asked: DayItem[]
  today: DayItem[]
  workspace: DayItem[]
  tools: DayItem[]
  adminWait: AgentDay[]
  needsFailed: boolean
  todayFailed: boolean
  needs: DayGroup & { agentsFailed?: boolean; inboxFailed?: boolean }
  meetings?: DayGroup
  tasks?: DayGroup
  onRetryNeeds?: () => void
  onRetryMeetings?: () => void
  onRetryTasks?: () => void
  onRetryInbox?: () => void
  resolve: InboxResolve
  open: (day: InboxDay) => void
  onAskAdmin: (item: AgentDay) => void
  rows: (items: DayItem[], label: string, answerHere: boolean, needsYou?: boolean) => ReactNode
  flags: ReadonlyMap<string, AgentFlag> | undefined
  api: ApiClient
  showDrawer: (tier: Tier, start?: number) => void
  onPage: boolean
}

const TriageContext = createContext<TriageState | null>(null)

function useTriage(): TriageState {
  const state = useContext(TriageContext)
  if (!state) throw new Error('Start here and Needs you need a Triage around them')
  return state
}

export function Triage({
  api,
  isAdmin = true,
  needs,
  meetings,
  tasks,
  now,
  onRetryNeeds,
  onRetryMeetings,
  onRetryTasks,
  onRetryInbox,
  agents,
  schedules,
  doneShown = true,
  children,
}: {
  api: ApiClient
  doneShown?: boolean
  agents?: AgentIndexRow[] | null
  schedules?: ScheduleRow[] | null
  isAdmin?: boolean
  needs: DayGroup & { agentsFailed?: boolean; inboxFailed?: boolean }
  meetings?: DayGroup
  tasks?: DayGroup
  now: Date
  onRetryNeeds?: () => void
  onRetryMeetings?: () => void
  onRetryTasks?: () => void
  onRetryInbox?: () => void
  children: ReactNode
}) {
  const [drawer, setDrawer] = useState<Tier | null>(null)
  const [from, setFrom] = useState(0)
  const [asking, setAsking] = useState<AgentDay | null>(null)
  const [picked, setPicked] = useState<InboxDay | null>(null)
  const resolve = useInboxResolve({ api, onFocusNext: focusNext })
  const weekQuery = useWeekWork(api, now, agents, schedules)
  const week = weekQuery && 'failed' in weekQuery ? null : weekQuery
  const weekFailed = !!weekQuery && 'failed' in weekQuery
  const inDone = new Set(
    doneShown && week
      ? weekLanes(week.dots, agents, schedules)
          .flatMap((lane) => lane.dots)
          .filter((dot) => dot.mark === 'needs' || dot.mark === 'running')
          .map((dot) => dot.agentId)
      : [],
  )
  const openFlags = useOpenAgentFlags(api)
  const blocksClose = (item: DayItem) =>
    item.kind === 'inbox' &&
    item.item.kind === 'agent_flag' &&
    !!item.item.target_id &&
    !!openFlags.data?.get(item.item.target_id)?.blocks_close
  const tiers = triage({ needs, meetings, tasks, now, isAdmin, inDone, blocksClose })
  const named = (item: DayItem): DayItem =>
    item.kind === 'inbox' ? { ...item, title: plainTitle(item.title) } : item
  const live = (items: DayItem[]) =>
    items.filter((item) => item.kind !== 'inbox' || !resolve.gone.has(item.item.id)).map(named)
  const opened = picked && !resolve.leaving.has(picked.item.id) ? picked : null
  const asked = live(tiers.needs)
  const today = live(tiers.today)
  const workspace = live(tiers.workspace)
  const tools = live(tiers.tools)
  const adminWait = tiers.adminWait.filter((item): item is AgentDay => item.kind === 'agent')
  const open = (day: InboxDay) => {
    setDrawer(null)
    setPicked(day)
  }
  const onAskAdmin = (item: AgentDay) => {
    setDrawer(null)
    setAsking(item)
  }
  const rows = (items: DayItem[], label: string, answerHere: boolean, needsYou = false) => (
    <Rows
      api={api}
      items={items}
      now={now}
      label={label}
      resolve={resolve}
      onOpen={open}
      answerHere={answerHere}
      needsYou={needsYou}
    />
  )
  const showDrawer = (tier: Tier, start = 0) => {
    setFrom(start)
    setDrawer(tier)
  }
  const state: TriageState = {
    now,
    weekFailed,
    doneShown,
    week,
    agents,
    schedules,
    isAdmin,
    pending:
      needs.state === 'loading' ||
      tasks?.state === 'loading' ||
      meetings?.state === 'loading' ||
      (doneShown && weekQuery === undefined) ||
      // Grouping and blockers-first need the open flags; showing flag rows before that reshuffles them.
      (openFlags.isLoading &&
        needs.items.some((item) => item.kind === 'inbox' && item.item.kind === 'agent_flag')),
    asked,
    today,
    workspace,
    tools,
    adminWait,
    needsFailed: needs.state === 'error' || !!needs.agentsFailed || !!needs.inboxFailed,
    todayFailed: meetings?.state === 'error',
    needs,
    meetings,
    tasks,
    onRetryNeeds,
    onRetryMeetings,
    onRetryTasks,
    onRetryInbox,
    resolve,
    open,
    onAskAdmin,
    rows,
    flags: openFlags.data,
    api,
    showDrawer,
    onPage: !opened && !drawer,
  }
  return (
    <TriageContext.Provider value={state}>
      {children}
      <Drawer
        open={drawer === 'needs'}
        onClose={() => setDrawer(null)}
        title="Waiting on you"
        count={asked.length}
        from={from}
      >
        {rows(asked, 'Everything waiting on you', !opened, true)}
      </Drawer>
      <Drawer
        open={drawer === 'workspace'}
        onClose={() => setDrawer(null)}
        title="Needs an admin"
        count={workspace.length}
        from={from}
      >
        {rows(workspace, 'Everything that needs an admin', !opened)}
      </Drawer>
      <Drawer
        open={drawer === 'tools'}
        onClose={() => setDrawer(null)}
        title={tasks?.source.name ?? 'From your connections'}
        count={tools.length}
        from={from}
      >
        {rows(tools, `Everything from ${tasks?.source.name ?? 'your connections'}`, !opened)}
      </Drawer>
      <Drawer
        open={drawer === 'today'}
        onClose={() => setDrawer(null)}
        title="Today"
        count={today.length}
        from={from}
      >
        {rows(today, 'Everything for today', !opened)}
      </Drawer>
      <NeedPanel api={api} day={opened} resolve={resolve} onClose={() => setPicked(null)} />
      <SidePanel
        open={!!asking}
        onOpenChange={(next) => !next && setAsking(null)}
        title={asking ? `Ask an admin about ${asking.title}` : ''}
        lead={asking ? <AgentMark agent={asking.agent} /> : undefined}
        subtitle={asking?.context}
      >
        {asking && (
          <div className="tw:pt-4">
            <TellSomeone
              key={asking.id}
              name={asking.title}
              message={adminMessage(asking.title, asking.context ?? 'it needs an admin')}
              whoHint="Your workspace admin, by name or Slack channel"
              about={`agent ${asking.agent.id}`}
              onCancel={() => setAsking(null)}
            />
          </div>
        )}
      </SidePanel>
    </TriageContext.Provider>
  )
}

export function TriageWeek() {
  const { week, weekFailed, agents, schedules, now } = useTriage()
  if (weekFailed) return <p className="whats-next__quiet">This week’s runs didn’t load.</p>
  if (!week) return null
  return (
    <WeekOfWork
      dots={week.dots}
      agents={agents}
      schedules={schedules}
      now={now}
      start={week.start}
      lastWeek={week.lastWeek}
      truncated={week.truncated}
    />
  )
}

export function useWeekShown(): boolean {
  const state = useContext(TriageContext)
  if (!state) return false
  if (state.week === undefined) return true
  return !!state.week && state.week.dots.some((dot) => dot.mark !== 'next')
}

export function useWeekRunCount(): number | undefined {
  const state = useContext(TriageContext)
  return state?.week ? state.week.dots.filter((dot) => dot.mark !== 'next').length : undefined
}

function TodayConnect({ group, brand }: { group?: DayGroup; brand: string }) {
  const pluginsOn = usePluginsDestination()
  if (!group || (group.state !== 'not-connected' && group.state !== 'expired')) return null
  const href = group.source.connectHref ?? connectionsHref(pluginsOn)
  const expired = group.state === 'expired'
  return (
    <p className="whats-next__quiet whats-next__connect">
      {expired
        ? `${group.source.name} needs you to sign in again, so ${brand} can prepare your meetings.`
        : `Connect your calendar and ${brand} prepares a brief before each meeting.`}{' '}
      <Button asChild variant="secondary" size="small">
        <AppLink href={href}>{expired ? 'Reconnect' : 'Connect'}</AppLink>
      </Button>
    </p>
  )
}

function WaitingEntries({
  entries,
  onPage,
}: {
  entries: ReturnType<typeof groupWaiting>
  onPage: boolean
}) {
  const { rows, api, open } = useTriage()
  // Consecutive single items share one list; a close group and the agents' flags are cards between them.
  const runs: ({ kind: 'items'; items: DayItem[] } | Exclude<WaitingEntry, { kind: 'item' }>)[] = []
  for (const entry of entries) {
    const last = runs.at(-1)
    if (entry.kind !== 'item') runs.push(entry)
    else if (last?.kind === 'items') last.items.push(entry.item)
    else runs.push({ kind: 'items', items: [entry.item] })
  }
  return (
    <>
      {runs.map((run) =>
        run.kind === 'group' ? (
          <CloseCard key={run.group.key} api={api} group={run.group} onOpen={open} />
        ) : run.kind === 'agents' ? (
          <AgentFlagsCard key="agents" agents={run.agents} onOpen={open} />
        ) : (
          <div key={`items-${run.items[0]?.id}`}>
            {rows(run.items, 'Waiting on you', onPage, true)}
          </div>
        ),
      )}
    </>
  )
}

export function WhatsNext({
  newcomer = false,
  brand = currentBrand().full,
}: {
  newcomer?: boolean
  brand?: string
}) {
  const {
    pending,
    asked,
    adminWait,
    needs,
    onRetryNeeds,
    onRetryInbox,
    rows,
    showDrawer,
    onPage,
    today,
    todayFailed,
    meetings,
    onRetryMeetings,
    agents,
    now,
    onAskAdmin,
    flags,
  } = useTriage()
  const entries = groupWaiting(asked, flags)
  const extraCount = entryCount(entries.slice(NEEDS_SHOWN))
  // A group can pull in a flag from further down, so the drawer starts at the first item not on the page.
  const shownIds = new Set(
    entries
      .slice(0, NEEDS_SHOWN)
      .flatMap(entryItems)
      .map((item) => item.id),
  )
  const drawerFrom = Math.max(
    asked.findIndex((item) => !shownIds.has(item.id)),
    0,
  )
  useRememberShape('needs', pending ? undefined : Math.min(asked.length, NEEDS_SHOWN))
  const remembered = lastShape('needs')
  useRememberShape('today', pending ? undefined : today.length)
  const canConnect = meetings?.state === 'not-connected' || meetings?.state === 'expired'
  const connect = canConnect ? <TodayConnect group={meetings} brand={brand} /> : null
  const calendarOn = meetings?.state === 'ready'
  const todayExtra = today.slice(TODAY_SHOWN)
  const failures = [
    needs.state === 'error' && {
      key: 'needs',
      title: 'What waits on you couldn’t be loaded',
      retry: onRetryNeeds,
    },
    needs.inboxFailed && {
      key: 'inbox',
      title: 'Decisions and requests didn’t load, so this list may be missing some',
      retry: onRetryInbox,
    },
    needs.agentsFailed && {
      key: 'agents',
      title: 'Your agents couldn’t be loaded',
      retry: onRetryNeeds,
    },
  ].filter(
    (failure): failure is { key: string; title: string; retry: (() => void) | undefined } =>
      !!failure,
  )
  const waitingQuiet =
    !pending && asked.length === 0 && adminWait.length === 0 && failures.length === 0
  const todayHidden = !pending && !calendarOn && !canConnect && !todayFailed
  const todayQuiet = !pending && calendarOn && today.length === 0 && !todayFailed
  const startLane = agents?.length === 0 && !pending
  const stacked = waitingQuiet || todayQuiet || (todayHidden && !startLane)
  return (
    <div className="whats-next-frame">
      <div
        className="whats-next"
        id={UP_NEXT_ID}
        data-triage=""
        data-layout={stacked ? 'stack' : undefined}
      >
        <LandingSection
          id={WAITING_ID}
          title="Waiting on you"
          count={pending ? undefined : asked.length}
          quiet={
            waitingQuiet
              ? newcomer
                ? `When ${brand} or a teammate needs your call, it shows up here`
                : 'Nothing waits on you'
              : undefined
          }
        >
          {!waitingQuiet && (
            <div className="whats-next__lane" data-lane="needs">
              {failures.map((failure) => (
                <SectionFailed key={failure.key} title={failure.title} onRetry={failure.retry} />
              ))}
              {pending
                ? (remembered ?? 3) > 0 && <LandingSkeletonRows rows={remembered ?? 3} />
                : asked.length > 0 && (
                    <>
                      <WaitingEntries entries={entries.slice(0, NEEDS_SHOWN)} onPage={onPage} />
                      {extraCount > 0 && (
                        <Button
                          variant="invisible"
                          size="small"
                          className="up-next__more"
                          onClick={() => showDrawer('needs', drawerFrom)}
                        >
                          Show {formatNumber(extraCount)} more
                        </Button>
                      )}
                    </>
                  )}
              {!pending && <AdminWait items={adminWait} now={now} onAsk={onAskAdmin} />}
            </div>
          )}
        </LandingSection>
        {(!todayHidden || startLane) && (
          <div className="whats-next__side">
            {!todayHidden && (
              <LandingSection
                id={TODAY_ID}
                title="Today"
                quiet={todayQuiet ? 'No more meetings today' : undefined}
              >
                {!todayQuiet && (
                  <div className="whats-next__lane" data-lane="today">
                    {meetings?.state === 'error' && (
                      <SectionFailed
                        title="Your meetings couldn’t be loaded"
                        onRetry={onRetryMeetings}
                      />
                    )}
                    {pending ? (
                      <LandingSkeletonRows rows={Math.max(lastShape('today') ?? 2, 1)} />
                    ) : (
                      <>
                        {today.length > 0 && rows(today.slice(0, TODAY_SHOWN), 'Today', onPage)}
                        {todayExtra.length > 0 && (
                          <Button
                            variant="invisible"
                            size="small"
                            className="up-next__more"
                            onClick={() => showDrawer('today', TODAY_SHOWN)}
                          >
                            Show {formatNumber(todayExtra.length)} more
                          </Button>
                        )}
                        {connect}
                      </>
                    )}
                  </div>
                )}
              </LandingSection>
            )}
            {startLane && (
              <div className="whats-next__lane" data-lane="start">
                <h3 className="whats-next__head">Put an agent to work</h3>
                <p className="whats-next__quiet">
                  Agents check your data on a schedule and report back here, so Home fills in on its
                  own.
                </p>
                <Button asChild variant="secondary" size="small">
                  <AppLink href="/agents">Set up an agent</AppLink>
                </Button>
              </div>
            )}
          </div>
        )}
      </div>
      <YourTools />
    </div>
  )
}

export const TOOLS_SHOWN = 5

function ToolHead({ group, count }: { group: DayGroup; count?: number }) {
  return (
    <div className="workspace-area__head">
      <h3 className="workspace-area__title tools-group__name">
        <McpIcon
          slug={group.source.slug}
          name={group.source.name}
          hasIcon={group.source.hasIcon}
          size={20}
        />
        {group.source.name}
        {count ? <span className="workspace-area__count">{formatNumber(count)}</span> : null}
      </h3>
      {group.state === 'ready' && group.more && (
        <AppLink className="workspace-area__link" href={group.more} external>
          Open in {group.source.name}
        </AppLink>
      )}
    </div>
  )
}

function ToolConnect({ group }: { group: DayGroup }) {
  const pluginsOn = usePluginsDestination()
  const href = group.source.connectHref ?? connectionsHref(pluginsOn)
  const expired = group.state === 'expired'
  return (
    <p className="whats-next__quiet whats-next__connect">
      {expired
        ? `Sign in to ${group.source.name} again to see what’s overdue or due today here.`
        : `Connect ${group.source.name} to see what’s overdue or due today here.`}{' '}
      <Button asChild variant="secondary" size="small">
        <AppLink href={href}>{expired ? 'Reconnect' : 'Connect'}</AppLink>
      </Button>
    </p>
  )
}

function YourTools() {
  const brand = useBrand()
  const { tasks, tools, pending, rows, showDrawer, onPage, onRetryTasks } = useTriage()
  useRememberShape('tools', pending ? undefined : Math.min(tools.length, TOOLS_SHOWN))
  const remembered = lastShape('tools')
  if (!tasks || tasks.state === 'not-offered') return null
  const name = tasks.source.name
  const connect = tasks.state === 'not-connected' || tasks.state === 'expired'
  const body =
    tasks.state === 'error' ? (
      <SectionFailed title={`Your ${name} items couldn’t be loaded`} onRetry={onRetryTasks} />
    ) : connect ? (
      <ToolConnect group={tasks} />
    ) : pending ? (
      <LandingSkeletonRows rows={Math.max(remembered ?? 1, 1)} />
    ) : tasks.unreadable ? (
      <p className="whats-next__quiet">
        {name} is connected, but {brand.full} can’t read your items there yet.
      </p>
    ) : tools.length === 0 ? (
      <p className="whats-next__quiet">Nothing overdue or due today in {name}.</p>
    ) : (
      <>
        {rows(tools.slice(0, TOOLS_SHOWN), name, onPage)}
        {tools.length > TOOLS_SHOWN && (
          <Button
            variant="invisible"
            size="small"
            className="up-next__more"
            onClick={() => showDrawer('tools', TOOLS_SHOWN)}
          >
            Show {formatNumber(tools.length - TOOLS_SHOWN)} more
          </Button>
        )}
      </>
    )
  return (
    <LandingSection title="From your connections" count={pending ? undefined : tools.length}>
      <div className="whats-next" data-triage="" data-layout="stack">
        <div className="whats-next__lane" data-lane="tools">
          <div className="workspace-area">
            <ToolHead group={tasks} count={pending ? undefined : tools.length} />
            {body}
          </div>
        </div>
      </div>
    </LandingSection>
  )
}

export const WORKSPACE_SHOWN = 5

export function WorkspaceSection() {
  const { pending, workspace, isAdmin, rows, showDrawer, onPage } = useTriage()
  useRememberShape('workspace', pending ? undefined : Math.min(workspace.length, WORKSPACE_SHOWN))
  if (!isAdmin) return null
  const ordered = WORKSPACE_AREAS.flatMap(({ area }) =>
    workspace.filter((item) => workspaceArea(item) === area),
  )
  const shown = ordered.slice(0, WORKSPACE_SHOWN)
  const remembered = lastShape('workspace')
  return (
    <LandingSection
      title="Needs an admin"
      count={pending ? undefined : workspace.length}
      quietPending={pending && remembered === 0}
      quiet={!pending && workspace.length === 0 ? 'Nothing needs an admin right now' : undefined}
      aside={<span className="workspace-upkeep__who">Only admins see this</span>}
    >
      {(pending ? (remembered ?? 1) > 0 : workspace.length > 0) && (
        <div className="whats-next" data-triage="" data-layout="stack">
          <div className="whats-next__lane" data-lane="workspace">
            {pending ? (
              <LandingSkeletonRows rows={remembered ?? 1} />
            ) : (
              <>
                {WORKSPACE_AREAS.map(({ area, title, href }) => {
                  const items = shown.filter((item) => workspaceArea(item) === area)
                  if (items.length === 0) return null
                  const all = ordered.filter((item) => workspaceArea(item) === area).length
                  return (
                    <div key={area} className="workspace-area">
                      <div className="workspace-area__head">
                        <h3 className="workspace-area__title">
                          {title} <span className="workspace-area__count">{formatNumber(all)}</span>
                        </h3>
                        <AppLink className="workspace-area__link" href={href}>
                          Open in Admin
                        </AppLink>
                      </div>
                      {rows(items, title, onPage)}
                    </div>
                  )
                })}
                {ordered.length > WORKSPACE_SHOWN && (
                  <Button
                    variant="invisible"
                    size="small"
                    className="up-next__more"
                    onClick={() => showDrawer('workspace', WORKSPACE_SHOWN)}
                  >
                    Show {formatNumber(ordered.length - WORKSPACE_SHOWN)} more
                  </Button>
                )}
              </>
            )}
          </div>
        </div>
      )}
    </LandingSection>
  )
}
