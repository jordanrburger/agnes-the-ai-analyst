import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import type { ApiClient } from '../../api/client'
import { AppLink, ListRow, Timestamp } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize, pluralWord } from '../../patterns/pluralize'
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
import { NUMBERS_ID, STAGE_BRIEF_ID } from './model'
import { taskFact } from './rowFacts'
import { LoadingRows, NeedItemRow } from './YourDay'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { TellSomeone, adminMessage } from './TellSomeone'
import { useMonitoringHome, type DescribedFinding } from './MonitoringHome'
import { lastShape, useRememberShape, useSettledHeight } from './lastShape'

export const NEEDS_SHOWN = 6
export const COMING_SHOWN = 3
export const UP_NEXT_ID = 'home-up-next'
export const COMING_ID = 'home-coming'

export type Tier = 'needs' | 'coming' | 'info'

const ROW_KIND: Partial<Record<DayItem['kind'], string>> = {
  agent: 'Agent',
  task: 'Task',
  meeting: 'Meeting',
}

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

export function upkeepLinks(
  items: DayItem[],
): { key: string; label: string; href: string; queue?: string }[] {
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
    if (!grouped) return [{ key: item.id, label: item.title, href: item.action.href, queue: kind }]
    if (seen.has(kind)) return []
    seen.add(kind)
    const label = UPKEEP[kind]
    return label
      ? [{ key: kind, label: label(sizes.get(kind)!), href: item.action.href, queue: kind }]
      : []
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
            {(day.context ?? whyLine(day)).startsWith(kindLabel(item)) ? (
              <span className="landing-day__kind">{day.context ?? whyLine(day)}</span>
            ) : (
              <>
                <span className="landing-day__kind">{kindLabel(item)}</span>
                {' · '}
                {day.context ?? whyLine(day)}
              </>
            )}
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
          <span className="landing-day__kind">Number</span>
          {' · '}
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
            disabledReason={monitoring?.busy ? 'Agnes is saving your last change.' : undefined}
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
      sub={
        <>
          <span className="landing-day__kind">Agent</span>
          {item.context ? ` · ${item.context}` : ''}
        </>
      }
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
          <NeedItemRow
            key={item.id}
            item={item}
            now={now}
            opensRow
            dense
            kind={ROW_KIND[item.kind]}
          />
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
  target?.parentElement?.querySelector<HTMLElement>('.list-row__main')?.focus()
}

const sentence = (text: string) => (/[.!?]$/.test(text.trim()) ? text.trim() : `${text.trim()}.`)

interface TriageState {
  now: Date
  isAdmin: boolean
  pending: boolean
  asked: DayItem[]
  coming: DayItem[]
  upkeep: { key: string; label: string; href: string; queue?: string }[]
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

export function StageBrief() {
  const { pending, asked, coming } = useTriage()
  const [slot, setSlot] = useState<HTMLElement | null>(null)
  useEffect(() => setSlot(document.getElementById(STAGE_BRIEF_ID)), [])
  if (!slot) return null
  const flagged = asked.filter(isFinding).length
  const facts = [
    {
      key: 'numbers',
      href: `#${NUMBERS_ID}`,
      count: flagged,
      label: pluralWord(flagged, 'number needs', 'numbers need') + ' attention',
      none: 'No numbers flagged',
      alert: flagged > 0,
    },
    {
      key: 'needs',
      href: `#${UP_NEXT_ID}`,
      count: asked.length,
      label: pluralWord(asked.length, 'thing needs', 'things need') + ' you',
      none: 'Nothing needs you',
      alert: false,
    },
    {
      key: 'coming',
      href: `#${COMING_ID}`,
      count: coming.length,
      label: 'coming up',
      none: 'Nothing coming up',
      alert: false,
    },
  ]
  return createPortal(
    <ul className="stage-brief" aria-label="Today at a glance" aria-busy={pending || undefined}>
      {facts.map((fact) => (
        <li key={fact.key}>
          <AppLink
            className="stage-brief__fact"
            href={fact.href}
            data-pending={pending || undefined}
          >
            {fact.alert && <span className="stage-brief__dot" aria-hidden="true" />}
            {pending || fact.count > 0 ? (
              <>
                <span className="stage-brief__count">
                  {pending ? '–' : formatNumber(fact.count)}
                </span>
                {fact.label}
              </>
            ) : (
              fact.none
            )}
          </AppLink>
        </li>
      ))}
    </ul>,
    slot,
  )
}

export function NeedsYou({
  newcomer = false,
  brand = 'Agnes',
}: {
  newcomer?: boolean
  brand?: string
}) {
  const { pending, asked, needsFailed, needs, onRetryNeeds, rows, showDrawer, onPage } = useTriage()
  const extra = asked.slice(NEEDS_SHOWN)
  useRememberShape('needs', pending ? undefined : Math.min(asked.length, NEEDS_SHOWN))
  const stable = useSettledHeight<HTMLDivElement>('needs', !pending)
  const remembered = lastShape('needs')
  return (
    <div className="up-next-needs" data-triage="" ref={stable.ref} style={stable.style}>
      <LandingSection
        id={UP_NEXT_ID}
        title="Needs you"
        count={pending || asked.length === 0 ? undefined : asked.length}
        quietPending={pending && remembered === 0}
        quiet={
          !pending && asked.length === 0 && !needsFailed
            ? newcomer
              ? `Welcome to ${brand}. Ask your first question above, and what needs you will show up here.`
              : 'You’re clear. Nothing needs you right now.'
            : undefined
        }
      >
        {needs.state === 'error' && (
          <SectionFailed title="What needs you couldn’t be loaded" onRetry={onRetryNeeds} />
        )}
        {needs.agentsFailed && (
          <SectionFailed title="Your agents couldn’t be loaded" onRetry={onRetryNeeds} />
        )}
        {pending
          ? (remembered ?? 3) > 0 && <LoadingRows count={remembered ?? 3} />
          : asked.length > 0 && (
              <>
                {rows(asked.slice(0, NEEDS_SHOWN), 'Needs you', onPage)}
                {extra.length > 0 && (
                  <Button
                    variant="invisible"
                    size="small"
                    className="up-next__more"
                    onClick={() => showDrawer('needs', NEEDS_SHOWN)}
                  >
                    Show {formatNumber(extra.length)} more
                  </Button>
                )}
              </>
            )}
      </LandingSection>
    </div>
  )
}

export function UpNext() {
  const {
    now,
    pending,
    coming,
    upkeep,
    quietTasks,
    stuck,
    comingFailed,
    meetings,
    tasks,
    onRetryMeetings,
    onRetryTasks,
    rows,
    showDrawer,
    onPage,
  } = useTriage()
  const seeAll = (tier: Tier) => (
    <Button variant="invisible" size="small" onClick={() => showDrawer(tier)}>
      See all
    </Button>
  )
  const infoCount = upkeep.length + quietTasks.length + stuck.length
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
        id={COMING_ID}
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
                      mark={<InboxMark kind="admin_queue" targetType={link.queue} size={28} />}
                      title={link.label}
                      sub={<span className="landing-day__kind">Admin queue</span>}
                    />
                  )),
                  ...stuck.map((item) => (
                    <ListRow
                      key={item.id}
                      href={`/agents?open=${encodeURIComponent(item.agent.id)}`}
                      mark={<AgentMark agent={item.agent} />}
                      title={item.title}
                      sub={
                        <>
                          <span className="landing-day__kind">Agent</span>
                          {` · ${item.context} · only an admin can stop it`}
                        </>
                      }
                      clamp={1}
                    />
                  )),
                  ...quietTasks.map((item) => (
                    <NeedItemRow key={item.id} item={item} now={now} opensRow dense kind="Task" />
                  )),
                ]}
              </LandingList>
            )}
      </LandingSection>
    </div>
  )
}
