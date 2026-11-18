import { Button, ButtonInline } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink, ListRow, Timestamp } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { LandingList, LandingSection } from '../../patterns/LandingPage'
import { InlineAnswer, ResolveRow } from '../../patterns/Resolve'
import { SectionFailed } from '../../patterns/SectionEmpty'
import { SidePanel, SidePanelSection } from '../../patterns/SidePanel'
import { decisionsApi } from '../decisions/api'
import { decideRequestPath, decisionRequestsApi } from '../decisions/requests'
import { InboxMark } from '../notifications/InboxMark'
import { kindLabel } from '../notifications/kinds'
import { bodyParts } from '../notifications/panels/panelFor'
import { NotificationResolve } from '../notifications/ResolveActions'
import { inlineKind, useInboxResolve, type InboxResolve } from '../notifications/useInboxResolve'
import { upcomingItems, type DayGroup, type DayItem } from './dayModel'
import { taskFact } from './rowFacts'
import { LoadingRows, NeedItemRow } from './YourDay'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { TellSomeone, adminMessage } from './TellSomeone'
import { useMonitoringHome, type DescribedFinding } from './MonitoringHome'
import { DeltaChip } from '../../patterns/DeltaChip'
import { Sparkline } from '../../patterns/Sparkline'
import { askInChat } from '../../patterns/askHandoff'
import { FactBadge } from './FactBadge'
import { helpQuestion } from './YourDay'
import { lastShape, useRememberShape, useSettledHeight } from './lastShape'

export const NEEDS_SHOWN = 5
export const COMING_SHOWN = 3
export const UP_NEXT_ID = 'home-up-next'
export const START_ID = 'home-start'

export type Tier = 'needs' | 'coming' | 'info'

type InboxDay = Extract<DayItem, { kind: 'inbox' }>
type AgentDay = Extract<DayItem, { kind: 'agent' }>

const TITLE_PREFIX = /^(a decision is needed|confirm a decision recorded in your name)\s*:\s*/i

export const plainTitle = (title: string) => {
  const stripped = title.replace(TITLE_PREFIX, '')
  return stripped.charAt(0).toUpperCase() + stripped.slice(1)
}

export const isWorkspaceItem = (item: DayItem) =>
  item.kind === 'signal' || (item.kind === 'inbox' && item.item.kind === 'admin_queue')

const isFinding = (item: DayItem) =>
  item.kind === 'inbox' && item.item.kind === 'monitoring_finding'

function needRank(item: DayItem, now: Date): number {
  if (isFinding(item)) return 0
  if (item.kind === 'agent') return item.urgent ? 1 : 3
  if (item.kind === 'inbox') return inlineKind(item.item) ? 2 : 4
  if (item.kind === 'task') return pressing(item, now) ? 1 : 5
  return 6
}

function quietTask(item: DayItem, now: Date) {
  return item.kind === 'task' && taskFact(item, now)?.kind === 'quiet'
}

function pressing(item: DayItem, now: Date) {
  if (item.kind !== 'task') return false
  const kind = taskFact(item, now)?.kind
  return kind === 'blocked' || kind === 'overdue' || kind === 'due-today'
}

const ready = (group: DayGroup | undefined) => (group?.state === 'ready' ? group.items : [])

export const ADMIN_FIXES: ReadonlySet<string> = new Set(['Allow tool', 'Raise budget'])

export const adminOnly = (item: DayItem, isAdmin: boolean) =>
  !isAdmin && item.kind === 'agent' && ADMIN_FIXES.has(item.action.label)

const stuckForMember = (item: DayItem, isAdmin: boolean) =>
  !isAdmin && item.kind === 'agent' && item.agent.stuck && !item.agent.failed

export function triage({
  needs,
  meetings,
  tasks,
  now,
  isAdmin = true,
}: {
  needs: DayGroup
  meetings?: DayGroup
  tasks?: DayGroup
  now: Date
  isAdmin?: boolean
}): Record<Tier, DayItem[]> {
  const taskItems = ready(tasks)
  const asked = [
    ...ready(needs).filter((item) => !isWorkspaceItem(item) && !stuckForMember(item, isAdmin)),
    ...taskItems.filter((item) => pressing(item, now)),
  ]
    .map((item, index) => ({ item, index }))
    .sort((a, b) => needRank(a.item, now) - needRank(b.item, now) || a.index - b.index)
    .map(({ item }) => item)
  return {
    needs: asked,
    coming: [
      ...upcomingItems(ready(meetings), now),
      ...taskItems.filter(
        (item) =>
          !pressing(item, now) &&
          !quietTask(item, now) &&
          !(item.kind === 'task' && item.stage === 'backlog' && !item.due),
      ),
    ],
    info: [
      ...ready(needs).filter(isWorkspaceItem),
      ...ready(needs).filter((item) => stuckForMember(item, isAdmin)),
      ...taskItems.filter((item) => quietTask(item, now)),
    ],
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

function whyLine(day: InboxDay): string {
  const { event, details } = bodyParts(day.item.body)
  return [event, ...details].filter(Boolean).join(' · ') || kindLabel(day.item)
}

function InboxRow({
  day,
  resolve,
  onOpen,
  answerHere,
}: {
  day: InboxDay
  resolve: InboxResolve
  onOpen: (day: InboxDay) => void
  answerHere: boolean
}) {
  const { item } = day
  const inline = inlineKind(item)
  return (
    <ResolveRow leaving={resolve.leaving.has(item.id)}>
      <span data-need={item.id} hidden />
      <ListRow
        onClick={() => onOpen(day)}
        aria-haspopup="dialog"
        mark={<InboxMark kind={item.kind} targetType={item.target_type} size={28} />}
        title={day.title}
        sub={
          <>
            {day.context ?? whyLine(day)}
            {day.at ? (
              <>
                {' · '}
                <Timestamp value={day.at} mode="relative" />
              </>
            ) : null}
          </>
        }
        clamp={1}
        action={
          inline ? (
            <NotificationResolve item={item} resolve={resolve} />
          ) : (
            <Button
              type="button"
              variant="secondary"
              size="small"
              aria-label={`${day.action.label}: ${day.title}`}
              onClick={() => onOpen(day)}
            >
              {day.action.label}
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

const SEVERITY: Record<string, string> = { critical: 'High', warning: 'Medium', info: 'Low' }

function FindingRow({
  day,
  finding,
  findingId,
  onFinding,
}: {
  day: InboxDay
  finding: DescribedFinding
  findingId: string
  onFinding: (findingId: string, draft?: boolean) => void
}) {
  const monitoring = useMonitoringHome()
  const severity = SEVERITY[finding.severity] ?? 'Medium'
  return (
    <ListRow
      onClick={() => onFinding(findingId)}
      aria-haspopup="dialog"
      mark={<InboxMark kind={day.item.kind} targetType={day.item.target_type} size={28} />}
      title={`${finding.name} needs attention`}
      sub={
        <>
          <span className="up-next__severity" data-severity={finding.severity}>
            {severity}
          </span>
          {' · '}
          {finding.headline}
          {day.at ? (
            <>
              {' · '}
              <Timestamp value={day.at} mode="relative" />
            </>
          ) : null}
        </>
      }
      note={finding.nextStep ? `Next: ${finding.nextStep}` : undefined}
      clamp={2}
      action={
        <span className="up-next__finding-actions">
          <Button
            type="button"
            variant="secondary"
            size="small"
            aria-label={`Draft a message about ${finding.name}`}
            onClick={() => onFinding(findingId, true)}
          >
            Draft a message
          </Button>
          <Button
            type="button"
            variant="invisible"
            size="small"
            aria-label={`Not a problem: ${finding.name}`}
            disabled={!!monitoring?.busy}
            disabledReason="Agnes is saving your last change."
            onClick={() => monitoring?.dismissFinding(findingId)}
          >
            Not a problem
          </Button>
        </span>
      }
    />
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

function AskAdminRow({ item, onAsk }: { item: AgentDay; onAsk: (item: AgentDay) => void }) {
  return (
    <ListRow
      href={`/agents?open=${encodeURIComponent(item.agent.id)}`}
      mark={<AgentMark agent={item.agent} />}
      title={item.title}
      sub={item.context}
      clamp={1}
      action={
        <Button
          type="button"
          variant="secondary"
          size="small"
          aria-label={`Ask an admin about ${item.title}`}
          onClick={() => onAsk(item)}
        >
          Ask an admin
        </Button>
      }
    />
  )
}

function Rows({
  items,
  now,
  label,
  resolve,
  onOpen,
  onFinding,
  answerHere,
  isAdmin,
  onAskAdmin,
}: {
  items: DayItem[]
  now: Date
  label: string
  resolve: InboxResolve
  onOpen: (day: InboxDay) => void
  onFinding: (findingId: string, draft?: boolean) => void
  answerHere: boolean
  isAdmin: boolean
  onAskAdmin: (item: AgentDay) => void
}) {
  const describe = useMonitoringHome()?.describeFinding
  return (
    <LandingList label={label}>
      {items.map((item) => {
        const findingId =
          item.kind === 'inbox' && item.item.kind === 'monitoring_finding'
            ? item.item.target_id
            : null
        const finding = findingId ? describe?.(findingId) : undefined
        if (item.kind === 'inbox' && findingId && finding)
          return (
            <FindingRow
              key={item.id}
              day={item}
              finding={finding}
              findingId={findingId}
              onFinding={onFinding}
            />
          )
        if (item.kind === 'agent' && adminOnly(item, isAdmin))
          return <AskAdminRow key={item.id} item={item} onAsk={onAskAdmin} />
        return item.kind === 'inbox' ? (
          <InboxRow
            key={item.id}
            day={item}
            resolve={resolve}
            onOpen={onOpen}
            answerHere={answerHere}
          />
        ) : (
          <NeedItemRow key={item.id} item={item} now={now} opensRow dense />
        )
      })}
    </LandingList>
  )
}

function DecisionDetails({ api, requestId }: { api: ApiClient; requestId: string }) {
  const request = useQuery({
    queryKey: ['decision-requests', 'detail', requestId],
    queryFn: () => decisionRequestsApi(api).detail(requestId),
  })
  if (request.isPending) return <LoadingRows count={2} />
  if (request.isError || !request.data) return null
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
  const decision = useQuery({
    queryKey: ['decisions', 'detail', decisionId],
    queryFn: () => decisionsApi(api).detail(decisionId),
  })
  if (decision.isPending) return <LoadingRows count={3} />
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
          Agnes and your agents treat this as settled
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
        day && item ? (
          <span className="up-next__panel-actions">
            {inline ? (
              <NotificationResolve item={item} resolve={resolve} />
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
      {day && item && !requestId && !decisionId && details}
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
  target?.parentElement
    ?.querySelector<HTMLElement>('.list-row__main, .start-card button, .start-card a')
    ?.focus()
}

export const START_SHOWN = 4

const sentence = (text: string) => (/[.!?]$/.test(text.trim()) ? text.trim() : `${text.trim()}.`)

interface TriageState {
  now: Date
  isAdmin: boolean
  pending: boolean
  asked: DayItem[]
  coming: DayItem[]
  upkeep: { key: string; label: string; href: string }[]
  quietTasks: DayItem[]
  stuck: AgentDay[]
  needsFailed: boolean
  comingFailed: boolean
  needs: DayGroup & { agentsFailed?: boolean }
  meetings?: DayGroup
  tasks?: DayGroup
  onRetryNeeds?: () => void
  onRetryMeetings?: () => void
  onRetryTasks?: () => void
  resolve: InboxResolve
  open: (day: InboxDay) => void
  onFinding: (findingId: string, draft?: boolean) => void
  onAskAdmin: (item: AgentDay) => void
  rows: (items: DayItem[], label: string, answerHere: boolean) => ReactNode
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
  children,
}: {
  api: ApiClient
  isAdmin?: boolean
  needs: DayGroup & { agentsFailed?: boolean }
  meetings?: DayGroup
  tasks?: DayGroup
  now: Date
  onRetryNeeds?: () => void
  onRetryMeetings?: () => void
  onRetryTasks?: () => void
  children: ReactNode
}) {
  const [drawer, setDrawer] = useState<Tier | null>(null)
  const [from, setFrom] = useState(0)
  const [asking, setAsking] = useState<AgentDay | null>(null)
  const [picked, setPicked] = useState<InboxDay | null>(null)
  const resolve = useInboxResolve({ api, onFocusNext: focusNext })
  const monitoring = useMonitoringHome()
  const tiers = triage({ needs, meetings, tasks, now, isAdmin })
  const named = (item: DayItem): DayItem => {
    if (item.kind !== 'inbox') return item
    const found =
      item.item.kind === 'monitoring_finding' && item.item.target_id
        ? monitoring?.describeFinding(item.item.target_id)
        : undefined
    return found
      ? { ...item, title: `${found.name} needs attention`, context: found.headline }
      : { ...item, title: plainTitle(item.title) }
  }
  const settledFinding = (item: DayItem) =>
    item.kind === 'inbox' &&
    item.item.kind === 'monitoring_finding' &&
    !!item.item.target_id &&
    !!monitoring?.findingSettled(item.item.target_id)
  const live = (items: DayItem[]) =>
    items
      .filter((item) => item.kind !== 'inbox' || !resolve.gone.has(item.item.id))
      .filter((item) => !settledFinding(item))
      .map(named)
  const opened = picked && !resolve.leaving.has(picked.item.id) ? picked : null
  const asked = live(tiers.needs)
  const coming = live(tiers.coming)
  const open = (day: InboxDay) => {
    setDrawer(null)
    const findingId = day.item.kind === 'monitoring_finding' ? day.item.target_id : null
    if (findingId && monitoring) monitoring.openFinding(findingId)
    else setPicked(day)
  }
  const onFinding = (findingId: string, draft?: boolean) => {
    setDrawer(null)
    monitoring?.openFinding(findingId, draft)
  }
  const onAskAdmin = (item: AgentDay) => {
    setDrawer(null)
    setAsking(item)
  }
  const rows = (items: DayItem[], label: string, answerHere: boolean) => (
    <Rows
      items={items}
      now={now}
      label={label}
      resolve={resolve}
      onOpen={open}
      onFinding={onFinding}
      answerHere={answerHere}
      isAdmin={isAdmin}
      onAskAdmin={onAskAdmin}
    />
  )
  const showDrawer = (tier: Tier, start = 0) => {
    setFrom(start)
    setDrawer(tier)
  }
  const state: TriageState = {
    now,
    isAdmin,
    pending:
      needs.state === 'loading' || tasks?.state === 'loading' || meetings?.state === 'loading',
    asked,
    coming,
    upkeep: upkeepLinks(tiers.info.filter(isWorkspaceItem)),
    quietTasks: tiers.info.filter((item) => item.kind === 'task'),
    stuck: tiers.info.filter((item): item is AgentDay => item.kind === 'agent'),
    needsFailed: needs.state === 'error' || !!needs.agentsFailed,
    comingFailed: meetings?.state === 'error' || tasks?.state === 'error',
    needs,
    meetings,
    tasks,
    onRetryNeeds,
    onRetryMeetings,
    onRetryTasks,
    resolve,
    open,
    onFinding,
    onAskAdmin,
    rows,
    showDrawer,
    onPage: !opened && !drawer,
  }
  return (
    <TriageContext.Provider value={state}>
      {children}
      <Drawer
        open={drawer === 'needs'}
        onClose={() => setDrawer(null)}
        title="Needs you"
        count={asked.length}
        from={from}
      >
        {rows(asked, 'Everything that needs you', !opened)}
      </Drawer>
      <Drawer
        open={drawer === 'coming'}
        onClose={() => setDrawer(null)}
        title="Coming up"
        count={coming.length}
      >
        {rows(coming, 'Everything coming up', !opened)}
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
              startOpen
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

function StartCard({ item }: { item: DayItem }) {
  const triageState = useTriage()
  const monitoring = useMonitoringHome()
  const { resolve, open, onFinding, onAskAdmin, isAdmin, now } = triageState
  if (item.kind === 'inbox') {
    const findingId = item.item.kind === 'monitoring_finding' ? item.item.target_id : null
    const finding = findingId ? monitoring?.describeFinding(findingId) : undefined
    if (findingId && finding)
      return (
        <article className="start-card">
          <p className="start-card__kind">
            <span className="start-card__dot" data-tone="bad" aria-hidden="true" />
            Number needs attention
          </p>
          <div className="start-card__figure">
            {finding.value && <span className="start-card__value">{finding.value}</span>}
            {finding.change && <DeltaChip {...finding.change} tone="neutral" />}
            <span className="start-card__name">{finding.name}</span>
          </div>
          {finding.series && finding.series.length > 1 && (
            <Sparkline values={finding.series} className="start-card__spark" />
          )}
          <p className="start-card__body">
            {sentence(finding.headline)}
            {finding.nextStep ? ` Next: ${sentence(finding.nextStep)}` : ''}
          </p>
          <div className="start-card__actions">
            <Button
              variant="primary"
              size="small"
              aria-label={`Draft a message about ${finding.name}`}
              onClick={() => onFinding(findingId, true)}
            >
              Draft a message
            </Button>
            <Button variant="invisible" size="small" onClick={() => onFinding(findingId)}>
              Open
            </Button>
          </div>
        </article>
      )
    const inline = inlineKind(item.item)
    return (
      <ResolveRow leaving={resolve.leaving.has(item.item.id)}>
        <span data-need={item.item.id} hidden />
        <article className="start-card">
          <p className="start-card__kind">
            <InboxMark kind={item.item.kind} targetType={item.item.target_type} size={20} />
            {kindLabel(item.item)}
          </p>
          <p className="start-card__title">{item.title}</p>
          {(item.context ?? whyLine(item)) !== kindLabel(item.item) && (
            <p className="start-card__body">{item.context ?? whyLine(item)}</p>
          )}
          <div className="start-card__actions">
            {inline ? (
              <NotificationResolve item={item.item} resolve={resolve} lead />
            ) : (
              <Button variant="primary" size="small" onClick={() => open(item)}>
                {item.action.label}
              </Button>
            )}
            {inline && (
              <Button variant="invisible" size="small" onClick={() => open(item)}>
                Details
              </Button>
            )}
          </div>
          {resolve.answering === item.item.id && triageState.onPage && (
            <InlineAnswer
              label={`Answer: ${item.title}`}
              busy={resolve.busy.has(item.item.id)}
              onSend={(text) => resolve.answer(item.item, text)}
              onCancel={() => resolve.setAnswering(null)}
            />
          )}
        </article>
      </ResolveRow>
    )
  }
  if (item.kind === 'agent') {
    const agentHref = `/agents?open=${encodeURIComponent(item.agent.id)}`
    return (
      <article className="start-card">
        <p className="start-card__kind">
          <AgentMark agent={item.agent} size={20} />
          {item.title}
        </p>
        <p className="start-card__title">{item.context || 'Needs you'}</p>
        <div className="start-card__actions">
          {adminOnly(item, isAdmin) ? (
            <Button variant="primary" size="small" onClick={() => onAskAdmin(item)}>
              Ask an admin
            </Button>
          ) : (
            <Button asChild variant="primary" size="small">
              <AppLink href={item.action.href}>{item.action.label}</AppLink>
            </Button>
          )}
          {item.action.href !== agentHref && (
            <Button asChild variant="invisible" size="small">
              <AppLink href={agentHref}>Open agent</AppLink>
            </Button>
          )}
        </div>
      </article>
    )
  }
  if (item.kind === 'task') {
    const fact = taskFact(item, now)
    return (
      <article className="start-card">
        <p className="start-card__kind">
          {fact && <FactBadge fact={fact} />}
          {['Task', item.key].filter(Boolean).join(' · ')}
        </p>
        <p className="start-card__title">{item.title}</p>
        <div className="start-card__actions">
          <Button
            variant="primary"
            size="small"
            onClick={() => void askInChat(helpQuestion(item), [], item.about)}
          >
            Help me
          </Button>
          <Button asChild variant="invisible" size="small">
            <AppLink href={item.action.href} external>
              Open in Linear
            </AppLink>
          </Button>
        </div>
      </article>
    )
  }
  return null
}

export function StartCards({
  newcomer = false,
  brand = 'Agnes',
}: {
  newcomer?: boolean
  brand?: string
}) {
  const { pending, asked, needsFailed, showDrawer } = useTriage()
  const cards = asked
    .filter((item) => item.kind === 'inbox' || item.kind === 'agent' || item.kind === 'task')
    .slice(0, START_SHOWN)
  useRememberShape('start', pending ? undefined : cards.length)
  const stable = useSettledHeight<HTMLDivElement>('start', !pending)
  const remembered = lastShape('start')
  return (
    <div ref={stable.ref} style={stable.style} data-triage="">
      <LandingSection
        id={START_ID}
        title="Start here"
        aside={
          asked.length > START_SHOWN ? (
            <ButtonInline color="link" onClick={() => showDrawer('needs')}>
              See all {formatNumber(asked.length)}
            </ButtonInline>
          ) : undefined
        }
        quietPending={pending && remembered === 0}
        quiet={
          !pending && cards.length === 0 && !needsFailed
            ? newcomer
              ? `Welcome to ${brand}. Ask your first question above, and what needs you will show up here.`
              : 'You’re clear. Nothing needs you right now.'
            : undefined
        }
      >
        {pending ? (
          remembered === 0 ? null : (
            <div className="start-cards" aria-busy="true" aria-label="Loading">
              {Array.from({ length: remembered ?? START_SHOWN }, (_, index) => (
                <div key={index} className="start-cards__item">
                  <div className="start-card start-card--pending" />
                </div>
              ))}
            </div>
          )
        ) : (
          cards.length > 0 && (
            <div className="start-cards" role="list" aria-label="Start here">
              {cards.map((item) => (
                <div role="listitem" key={item.id} className="start-cards__item">
                  <StartCard item={item} />
                </div>
              ))}
            </div>
          )
        )}
      </LandingSection>
    </div>
  )
}

export function UpNext() {
  const {
    now,
    pending,
    asked,
    coming,
    upkeep,
    quietTasks,
    stuck,
    needsFailed,
    comingFailed,
    needs,
    meetings,
    tasks,
    onRetryNeeds,
    onRetryMeetings,
    onRetryTasks,
    rows,
    showDrawer,
    onPage,
  } = useTriage()
  const shown = new Set(
    asked
      .filter((item) => item.kind === 'inbox' || item.kind === 'agent' || item.kind === 'task')
      .slice(0, START_SHOWN)
      .map((item) => item.id),
  )
  const rest = asked.filter((item) => !shown.has(item.id))
  const extra = rest.slice(NEEDS_SHOWN)
  const seeAll = (tier: Tier) => (
    <ButtonInline color="link" onClick={() => showDrawer(tier)}>
      See all
    </ButtonInline>
  )
  const infoCount = upkeep.length + quietTasks.length + stuck.length
  useRememberShape('needs', pending ? undefined : Math.min(rest.length, NEEDS_SHOWN))
  useRememberShape('coming', pending ? undefined : Math.min(coming.length, COMING_SHOWN))
  useRememberShape('info', pending ? undefined : infoCount)
  const loading = (section: string, fallback: number) => {
    const count = lastShape(section) ?? fallback
    return count > 0 ? <LoadingRows count={count} /> : undefined
  }
  const quietLoading = (section: string) => pending && lastShape(section) === 0
  const stable = useSettledHeight<HTMLDivElement>('triage', !pending)
  return (
    <div className="up-next-tiers" data-triage="" ref={stable.ref} style={stable.style}>
      <LandingSection
        id={UP_NEXT_ID}
        title="Needs you"
        count={pending || rest.length === 0 ? undefined : rest.length}
        aside={rest.length > NEEDS_SHOWN ? seeAll('needs') : undefined}
        quietPending={quietLoading('needs')}
        quiet={
          !pending && rest.length === 0 && !needsFailed ? 'Nothing else needs you.' : undefined
        }
      >
        {needs.state === 'error' && (
          <SectionFailed title="What needs you couldn’t be loaded" onRetry={onRetryNeeds} />
        )}
        {needs.agentsFailed && (
          <SectionFailed title="Your agents couldn’t be loaded" onRetry={onRetryNeeds} />
        )}
        {pending
          ? loading('needs', 3)
          : rest.length > 0 && (
              <>
                {rows(rest.slice(0, NEEDS_SHOWN), 'Needs you', onPage)}
                {extra.length > 0 && (
                  <ButtonInline
                    color="link"
                    className="up-next__more"
                    onClick={() => showDrawer('needs', START_SHOWN + NEEDS_SHOWN)}
                  >
                    Show {formatNumber(extra.length)} more
                  </ButtonInline>
                )}
              </>
            )}
      </LandingSection>
      <LandingSection
        title="Coming up"
        count={pending ? undefined : coming.length}
        aside={coming.length > COMING_SHOWN ? seeAll('coming') : undefined}
        quietPending={quietLoading('coming')}
        quiet={
          !pending && coming.length === 0 && !comingFailed ? 'Nothing scheduled today' : undefined
        }
      >
        {meetings?.state === 'error' && (
          <SectionFailed title="Your meetings couldn’t be loaded" onRetry={onRetryMeetings} />
        )}
        {tasks?.state === 'error' && (
          <SectionFailed title="Your tasks couldn’t be loaded" onRetry={onRetryTasks} />
        )}
        {pending
          ? loading('coming', 2)
          : coming.length > 0 && rows(coming.slice(0, COMING_SHOWN), 'Coming up', onPage)}
      </LandingSection>
      <LandingSection
        title="For your information"
        count={pending ? undefined : infoCount}
        quietPending={quietLoading('info')}
        quiet={!pending && infoCount === 0 ? 'Nothing new in your workspace' : undefined}
      >
        {pending
          ? loading('info', 1)
          : infoCount > 0 && (
              <LandingList label="For your information">
                {[
                  ...upkeep.map((link) => (
                    <ListRow
                      key={link.key}
                      href={link.href}
                      mark={<InboxMark kind="admin_queue" size={28} />}
                      title={link.label}
                    />
                  )),
                  ...stuck.map((item) => (
                    <ListRow
                      key={item.id}
                      href={`/agents?open=${encodeURIComponent(item.agent.id)}`}
                      mark={<AgentMark agent={item.agent} />}
                      title={item.title}
                      sub={`${item.context} · only an admin can stop it`}
                      clamp={1}
                    />
                  )),
                  ...quietTasks.map((item) => (
                    <NeedItemRow key={item.id} item={item} now={now} opensRow dense />
                  )),
                ]}
              </LandingList>
            )}
      </LandingSection>
    </div>
  )
}
