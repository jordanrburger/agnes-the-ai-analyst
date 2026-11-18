import { Button, ButtonInline } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { Fragment, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink, ListRow, Timestamp } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { LandingList, LandingSection } from '../../patterns/LandingPage'
import { InlineAnswer, ResolveRow } from '../../patterns/Resolve'
import { SectionFailed } from '../../patterns/SectionEmpty'
import { SidePanel, SidePanelSection } from '../../patterns/SidePanel'
import { decideRequestPath, decisionRequestsApi } from '../decisions/requests'
import { InboxMark } from '../notifications/InboxMark'
import { kindLabel } from '../notifications/kinds'
import { bodyParts } from '../notifications/panels/panelFor'
import { NotificationResolve } from '../notifications/ResolveActions'
import { inlineKind, useInboxResolve, type InboxResolve } from '../notifications/useInboxResolve'
import { upcomingItems, type DayGroup, type DayItem } from './dayModel'
import { taskFact } from './rowFacts'
import { LoadingRows, NeedItemRow } from './YourDay'
import { useMonitoringHome, type DescribedFinding } from './MonitoringHome'

export const NEEDS_SHOWN = 5
export const COMING_SHOWN = 3
export const UP_NEXT_ID = 'home-up-next'

export type Tier = 'needs' | 'coming' | 'info'

type InboxDay = Extract<DayItem, { kind: 'inbox' }>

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

function pressing(item: DayItem, now: Date) {
  if (item.kind !== 'task') return false
  const kind = taskFact(item, now)?.kind
  return kind === 'blocked' || kind === 'overdue' || kind === 'due-today'
}

const ready = (group: DayGroup | undefined) => (group?.state === 'ready' ? group.items : [])

export function triage({
  needs,
  meetings,
  tasks,
  now,
}: {
  needs: DayGroup
  meetings?: DayGroup
  tasks?: DayGroup
  now: Date
}): Record<Tier, DayItem[]> {
  const taskItems = ready(tasks)
  const asked = [
    ...ready(needs).filter((item) => !isWorkspaceItem(item)),
    ...taskItems.filter((item) => pressing(item, now)),
  ]
    .map((item, index) => ({ item, index }))
    .sort((a, b) => needRank(a.item, now) - needRank(b.item, now) || a.index - b.index)
    .map(({ item }) => item)
  return {
    needs: asked,
    coming: [
      ...upcomingItems(ready(meetings), now),
      ...taskItems.filter((item) => !pressing(item, now)),
    ],
    info: ready(needs).filter(isWorkspaceItem),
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

function Rows({
  items,
  now,
  label,
  resolve,
  onOpen,
  onFinding,
  answerHere,
}: {
  items: DayItem[]
  now: Date
  label: string
  resolve: InboxResolve
  onOpen: (day: InboxDay) => void
  onFinding: (findingId: string, draft?: boolean) => void
  answerHere: boolean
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
  const primary = requestId ? decideRequestPath(requestId) : item?.url || day?.action.href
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
      {day && item && !requestId && (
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
      )}
    </SidePanel>
  )
}

function Drawer({
  open,
  onClose,
  title,
  count,
  children,
}: {
  open: boolean
  onClose: () => void
  title: string
  count: number
  children: ReactNode
}) {
  return (
    <SidePanel
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title={title}
      subtitle={pluralize(count, 'item')}
    >
      {children}
    </SidePanel>
  )
}

function focusNext(id: string) {
  const marks = [...document.querySelectorAll<HTMLElement>(`#${UP_NEXT_ID} [data-need]`)]
  const index = marks.findIndex((mark) => mark.dataset.need === id)
  const target = marks[index + 1] ?? marks[index - 1]
  target?.parentElement?.querySelector<HTMLElement>('.list-row__main')?.focus()
}

export function UpNext({
  api,
  needs,
  meetings,
  tasks,
  now,
  onRetryNeeds,
  onRetryMeetings,
  onRetryTasks,
}: {
  api: ApiClient
  needs: DayGroup & { agentsFailed?: boolean }
  meetings?: DayGroup
  tasks?: DayGroup
  now: Date
  onRetryNeeds?: () => void
  onRetryMeetings?: () => void
  onRetryTasks?: () => void
}) {
  const [drawer, setDrawer] = useState<Tier | null>(null)
  const [picked, setPicked] = useState<InboxDay | null>(null)
  const resolve = useInboxResolve({ api, onFocusNext: focusNext })
  const monitoring = useMonitoringHome()
  const tiers = triage({ needs, meetings, tasks, now })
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
  const upkeep = upkeepLinks(tiers.info)
  const open = (day: InboxDay) => {
    setDrawer(null)
    const findingId = day.item.kind === 'monitoring_finding' ? day.item.target_id : null
    if (findingId && monitoring) monitoring.openFinding(findingId)
    else setPicked(day)
  }
  const pending =
    needs.state === 'loading' || tasks?.state === 'loading' || meetings?.state === 'loading'
  const rows = (items: DayItem[], label: string, answerHere: boolean) => (
    <Rows
      items={items}
      now={now}
      label={label}
      resolve={resolve}
      onOpen={open}
      onFinding={(findingId, draft) => {
        setDrawer(null)
        monitoring?.openFinding(findingId, draft)
      }}
      answerHere={answerHere}
    />
  )
  const onPage = !opened && !drawer
  const extra = asked.slice(NEEDS_SHOWN)
  const seeAll = (tier: Tier) => (
    <ButtonInline color="link" onClick={() => setDrawer(tier)}>
      See all
    </ButtonInline>
  )
  return (
    <div className="up-next-tiers">
      <LandingSection
        id={UP_NEXT_ID}
        title="Needs you"
        count={pending ? undefined : asked.length}
        aside={asked.length > NEEDS_SHOWN ? seeAll('needs') : undefined}
      >
        {needs.state === 'error' && (
          <SectionFailed title="What needs you couldn’t be loaded" onRetry={onRetryNeeds} />
        )}
        {needs.agentsFailed && (
          <SectionFailed title="Your agents couldn’t be loaded" onRetry={onRetryNeeds} />
        )}
        {pending ? (
          <LoadingRows count={4} />
        ) : asked.length > 0 ? (
          <>
            {rows(asked.slice(0, NEEDS_SHOWN), 'Needs you', onPage)}
            {extra.length > 0 && (
              <p className="landing-quiet tw:m-0">
                <ButtonInline color="link" onClick={() => setDrawer('needs')}>
                  {formatNumber(extra.length)} more
                </ButtonInline>
                : {extra.map((item) => item.title).join(', ')}
              </p>
            )}
          </>
        ) : needs.state === 'error' ? null : (
          <p className="landing-quiet tw:m-0">You’re clear. Nothing needs you right now.</p>
        )}
      </LandingSection>
      <LandingSection
        title="Coming up"
        count={pending ? undefined : coming.length}
        aside={coming.length > COMING_SHOWN ? seeAll('coming') : undefined}
      >
        {meetings?.state === 'error' && (
          <SectionFailed title="Your meetings couldn’t be loaded" onRetry={onRetryMeetings} />
        )}
        {tasks?.state === 'error' && (
          <SectionFailed title="Your tasks couldn’t be loaded" onRetry={onRetryTasks} />
        )}
        {pending ? (
          <LoadingRows count={2} />
        ) : coming.length > 0 ? (
          rows(coming.slice(0, COMING_SHOWN), 'Coming up', onPage)
        ) : meetings?.state === 'error' || tasks?.state === 'error' ? null : (
          <p className="landing-quiet tw:m-0">Nothing else coming up today.</p>
        )}
      </LandingSection>
      <LandingSection title="For your information" count={pending ? undefined : upkeep.length}>
        {pending ? (
          <LoadingRows count={1} />
        ) : upkeep.length > 0 ? (
          <p className="landing-quiet tw:m-0">
            {upkeep.map((link, index) => (
              <Fragment key={link.key}>
                {index > 0 && ' · '}
                <AppLink href={link.href}>{link.label}</AppLink>
              </Fragment>
            ))}
          </p>
        ) : (
          <p className="landing-quiet tw:m-0">Nothing new in your workspace.</p>
        )}
      </LandingSection>
      <Drawer
        open={drawer === 'needs'}
        onClose={() => setDrawer(null)}
        title="Needs you"
        count={asked.length}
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
    </div>
  )
}
