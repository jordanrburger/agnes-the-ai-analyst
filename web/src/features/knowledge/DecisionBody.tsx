import { Button } from '@keboola/design'
import {
  AppLink,
  FactList,
  KindTile,
  ReadMore,
  SidePanelSection,
  formatAbsolute,
  type Fact,
  type IndexAside,
} from '../../patterns'
import { askInChat } from '../../patterns/askHandoff'
import type { DecisionHeaderActions } from '../decisions/actions'
import type { RequestHeaderActions } from '../decisions/request-actions'
import {
  askedByText,
  newRequestPath,
  requestPath,
  type DecisionRequest,
} from '../decisions/requests'
import { newDecisionPath, type Decision } from '../decisions/types'
import {
  NO_AREA,
  decisionKey,
  decisionMark,
  decisionNeedsYou,
  requestMark,
  requestNeedsYou,
  type KnowledgeDecisionRow,
} from './decisionGroups'
import type { ApiClient } from '../../api/client'
import { OpenReports } from './OpenReports'
import {
  Lead,
  PanelBody,
  PanelMeta,
  ReportFooter,
  WaitingOnYou,
  composeBar,
  type ReportOpener,
} from './panelParts'
import type { ReportTarget } from './report'
import { pluralize } from '../../patterns/pluralize'

const day = (value: string) => formatAbsolute(value, { dateOnly: true })

const SOURCE_LABELS: Record<string, string> = {
  open_question: 'An open knowledge question',
  decision_request: 'A decision request',
  decision_offer: 'A decision card in a conversation',
  memory_item: 'A memory item',
  memory_proposal: 'A memory proposal',
  artifact_decision: 'A decision in an artifact',
  conversation: 'A conversation',
  url: 'A link',
}

export function askAboutDecisionItem(kind: 'request' | 'decision', title: string) {
  void askInChat(
    kind === 'request'
      ? `What is still open about the decision request “${title}”, and who decides it?`
      : `What did the company decide in “${title}”, and when does it apply?`,
  )
}

export const askAboutDecision = (row: KnowledgeDecisionRow) =>
  askAboutDecisionItem(row.kind, row.title)

function list(names: readonly string[]): string {
  if (names.length <= 3) {
    return names.length > 1
      ? `${names.slice(0, -1).join(', ')} or ${names[names.length - 1]}`
      : (names[0] ?? '')
  }
  return `${names.slice(0, 3).join(', ')} or ${names.length - 3} more`
}

export function requestWaiting(row: DecisionRequest, viewerId: string | null): string | null {
  if (row.status === 'draft' && row.can_confirm) {
    return 'Your agent drafted this request. Confirm it to send it to the people who decide for this domain.'
  }
  if (requestNeedsYou(row, viewerId)) {
    return 'You decide for this domain. Record the decision, or decline the request with a note.'
  }
  return null
}

export function decisionWaiting(row: Decision, viewerId: string | null): string | null {
  return decisionNeedsYou(row, viewerId)
    ? 'This decision was recorded in your name. Confirm it to make it binding. Until then no agent follows it.'
    : null
}

function Sources({ row }: { row: Decision }) {
  if (row.source_refs.length === 0) return null
  return (
    <SidePanelSection title="Sources">
      <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
        {row.source_refs.map((ref) => (
          <li key={`${ref.type}:${ref.id}`}>
            {ref.type === 'url' && /^https?:\/\//i.test(ref.id) ? (
              <AppLink href={ref.id}>{ref.id}</AppLink>
            ) : ref.type === 'decision_request' ? (
              <AppLink href={requestPath(ref.id)}>{SOURCE_LABELS[ref.type]}</AppLink>
            ) : (
              (SOURCE_LABELS[ref.type] ?? ref.type)
            )}
          </li>
        ))}
      </ul>
    </SidePanelSection>
  )
}

function Settles({ row }: { row: Decision }) {
  const count = row.settles_count
  if (count === 0) return null
  return (
    <SidePanelSection title={`Settles ${pluralize(count, 'memory item')}`}>
      {row.settles.length > 0 ? (
        <ul className="tw:m-0 tw:flex tw:list-disc tw:flex-col tw:gap-1 tw:pl-5">
          {row.settles.map((item) => (
            <li key={item.id}>{item.title}</li>
          ))}
        </ul>
      ) : null}
    </SidePanelSection>
  )
}

function DecisionHistory({
  row,
  successor,
  ctx,
}: {
  row: Decision
  successor: Decision | undefined
  ctx: DecisionPanelContext
}) {
  const facts: Fact[] = []
  if (row.supersedes) {
    facts.push({
      label: 'Replaces',
      value: (
        <AppLink href={ctx.hrefFor(decisionKey(row.supersedes.id))}>{row.supersedes.title}</AppLink>
      ),
    })
  } else if (row.supersedes_id) {
    facts.push({ label: 'Replaces', value: 'An earlier decision' })
  }
  if (successor) {
    facts.push({
      label: 'Replaced by',
      value: <AppLink href={ctx.hrefFor(decisionKey(successor.id))}>{successor.title}</AppLink>,
    })
  }
  if (row.reaffirmed_at) facts.push({ label: 'Reaffirmed', value: day(row.reaffirmed_at) })
  if (row.retired_at) facts.push({ label: 'Retired', value: day(row.retired_at) })
  if (row.rejected_at) {
    facts.push({
      label: row.rejected_by && row.rejected_by === row.recorded_by ? 'Withdrawn' : 'Rejected',
      value: day(row.rejected_at),
    })
  }
  if (row.retire_reason) facts.push({ label: 'Retired because', value: row.retire_reason })
  if (row.reject_note) facts.push({ label: 'Note', value: row.reject_note })
  if (facts.length === 0) return null
  return (
    <SidePanelSection title="History">
      <FactList facts={facts} layout="properties" />
    </SidePanelSection>
  )
}

export interface DecisionPanelContext {
  api?: ApiClient
  rows: readonly KnowledgeDecisionRow[]
  viewerId: string | null
  hrefFor: (key: string) => string
  report?: ReportOpener
}

export function DecisionPanelBody({ row, ctx }: { row: Decision; ctx: DecisionPanelContext }) {
  const successor =
    ctx.rows.find((r) => r.decision?.supersedes_id === row.id)?.decision ?? undefined
  const waiting = decisionWaiting(row, ctx.viewerId)
  const facts: (Fact | null)[] = [
    ...(row.status === 'pending'
      ? [
          { label: 'Recorded', value: day(row.decided_at) },
          {
            label: 'Waiting on',
            value:
              ctx.viewerId !== null && row.decided_by_user_id === ctx.viewerId
                ? 'You'
                : row.decided_by_name,
          },
        ]
      : [
          {
            label: 'Decided by',
            value: `${ctx.viewerId !== null && row.decided_by_user_id === ctx.viewerId ? 'You' : row.decided_by_name}, ${day(row.decided_at)}`,
          },
        ]),
    row.review_by
      ? {
          label: 'Review by',
          value: row.review_overdue ? `${day(row.review_by)} (overdue)` : day(row.review_by),
          tone: row.review_overdue ? 'warn' : undefined,
        }
      : null,
  ]
  return (
    <PanelBody>
      {ctx.api ? (
        <OpenReports api={ctx.api} target={{ type: 'decision', id: row.id, name: row.title }} />
      ) : null}
      {waiting ? <WaitingOnYou>{waiting}</WaitingOnYou> : null}
      <Lead text={row.statement} title={row.title} />
      <FactList facts={facts.filter((f): f is Fact => f !== null)} layout="properties" />
      {row.rationale ? (
        <SidePanelSection title="Why">
          <ReadMore lines={5}>{row.rationale}</ReadMore>
        </SidePanelSection>
      ) : null}
      <Settles row={row} />
      <Sources row={row} />
      <DecisionHistory row={row} successor={successor} ctx={ctx} />
      <ReportFooter report={ctx.report} target={decisionTarget(row)} />
    </PanelBody>
  )
}

function Readings({ row }: { row: DecisionRequest }) {
  if (row.readings.length === 0) return null
  return (
    <SidePanelSection title="Ways to answer it">
      <ul className="tw:m-0 tw:flex tw:list-disc tw:flex-col tw:gap-1 tw:pl-5">
        {row.readings.map((reading, index) => (
          <li key={index}>
            <strong>{String(reading.label ?? '')}</strong>: {String(reading.statement ?? '')}
            {reading.implies ? ` (${String(reading.implies)})` : ''}
          </li>
        ))}
      </ul>
    </SidePanelSection>
  )
}

export function RequestPanelBody({
  row,
  ctx,
}: {
  row: DecisionRequest
  ctx: DecisionPanelContext
}) {
  const routed = row.unowned
    ? 'Admins decide, nobody holds decision rights for this domain'
    : row.decider_names.length > 0
      ? list(
          row.decider_names.map((name, i) =>
            ctx.viewerId !== null && row.decider_ids[i] === ctx.viewerId ? 'You' : name,
          ),
        )
      : null
  const waiting = requestWaiting(row, ctx.viewerId)
  const mine = ctx.viewerId !== null && row.requested_by === ctx.viewerId
  const facts: (Fact | null)[] = [
    { label: 'Asked by', value: askedByText(row.requested_by_name, row.votes, mine) },
    { label: 'Asked', value: day(row.requested_at) },
    routed && row.status === 'open' ? { label: 'Goes to', value: routed } : null,
    row.decision
      ? {
          label: row.linked_by ? 'Answered by' : 'Decided',
          value: (
            <AppLink href={ctx.hrefFor(decisionKey(row.decision.id))}>{row.decision.title}</AppLink>
          ),
        }
      : null,
    row.close_note ? { label: 'Note', value: row.close_note } : null,
  ]
  return (
    <PanelBody>
      {ctx.api ? (
        <OpenReports
          api={ctx.api}
          target={{ type: 'decision_request', id: row.id, name: row.question }}
        />
      ) : null}
      {waiting ? <WaitingOnYou>{waiting}</WaitingOnYou> : null}
      <Lead text={row.context || 'No context was given.'} title={row.question} />
      <FactList facts={facts.filter((f): f is Fact => f !== null)} layout="properties" />
      <Readings row={row} />
      <ReportFooter report={ctx.report} target={requestTarget(row)} />
    </PanelBody>
  )
}

export const decisionTarget = (row: Decision): ReportTarget => ({
  type: 'decision',
  id: row.id,
  name: row.title,
  ...(row.binding ? { hide: ['undecided' as const] } : {}),
})

const requestTarget = (row: DecisionRequest): ReportTarget => ({
  type: 'decision_request',
  id: row.id,
  name: row.question,
})

export function decisionReportTarget(row: KnowledgeDecisionRow): ReportTarget {
  return row.request ? requestTarget(row.request) : decisionTarget(row.decision!)
}

export function decisionSubtitle(row: KnowledgeDecisionRow): string {
  return [row.request ? 'Decision request' : 'Decision', row.area ?? NO_AREA].join(' · ')
}

export function decisionAside({
  row,
  ctx,
  actions,
  onClose,
  report,
}: {
  row: KnowledgeDecisionRow | undefined
  ctx: DecisionPanelContext
  actions: DecisionHeaderActions | RequestHeaderActions
  onClose: () => void
  report?: ReportOpener
}): IndexAside {
  if (!row) return { open: false, label: 'Decision', onClose, title: '', content: null }
  const request = row.request
  const status = request
    ? requestMark(request, true, ctx.viewerId)
    : decisionMark(row.decision!, true, ctx.viewerId)
  return {
    open: true,
    label: request ? 'Decision request' : 'Decision',
    onClose,
    title: row.title,
    lead: request ? (
      <KindTile kind="question" tone="page" size={40} />
    ) : (
      <KindTile kind="flag" tone="collection" size={40} />
    ),
    subtitle: <PanelMeta meta={decisionSubtitle(row)} status={status} />,
    focusKey: row.key,
    bar: {
      ...composeBar({
        primary: actions.primaryAction,
        menu: actions.menu,
        onAsk: () => askAboutDecision(row),
        report,
        target: decisionReportTarget(row),
        fullPage: row.href,
        link: row.href,
      }),
    },
    content: request ? (
      <RequestPanelBody row={request} ctx={{ ...ctx, report }} />
    ) : (
      <DecisionPanelBody row={row.decision!} ctx={{ ...ctx, report }} />
    ),
  }
}

export function DecisionsEmptyAction({ canRecord }: { canRecord: boolean }) {
  return canRecord ? (
    <Button asChild variant="primary">
      <AppLink href={newDecisionPath()}>Record a decision</AppLink>
    </Button>
  ) : (
    <Button asChild variant="secondary">
      <AppLink href={newRequestPath()}>Ask for a decision</AppLink>
    </Button>
  )
}
