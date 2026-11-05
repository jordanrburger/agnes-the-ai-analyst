import type { CuratorReview } from './curatorReview'
import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import {
  AppLink,
  FactList,
  KindTile,
  Note,
  ReadMore,
  SidePanelSection,
  formatAbsolute,
  type Fact,
  type IndexAside,
} from '../../patterns'
import { askInChat } from '../../patterns/askHandoff'
import { itemPath, proposalPath } from '../improvement/paths'
import { taughtIn } from '../received-memory/columns'
import { decisionKey } from './decisionGroups'
import { knowledgePath } from './tabs'
import { APPLIES_TO, CHECKED, appliesDetail, type KnowledgeMemoryRow } from './memoryGroups'
import { memoryMenu, type MemoryActions } from './memoryActions'
import type { ApiClient } from '../../api/client'
import { OpenReports } from './OpenReports'
import {
  Lead,
  PanelBody,
  PanelMeta,
  ReportFooter,
  WaitingOnYou,
  composeBar,
  type PanelStatus,
  type ReportOpener,
} from './panelParts'
import type { ReportTarget } from './report'

const day = (value: string) => formatAbsolute(value, { dateOnly: true })

export interface MemoryPanelContext {
  review?: CuratorReview
  api?: ApiClient
  rows: readonly KnowledgeMemoryRow[]
  isAdmin: boolean
  reviewer: boolean
  hrefFor: (itemId: string) => string
  report?: ReportOpener
}

export const decisionPanelHref = (decisionId: string) =>
  `${knowledgePath('decisions')}?sel=${encodeURIComponent(decisionKey(decisionId))}`

export function askAboutMemory(row: KnowledgeMemoryRow) {
  void askInChat(
    `What does the memory item “${row.title}” say, where did it come from, and does it still hold?`,
  )
}

export function memoryPanelMark(row: KnowledgeMemoryRow): PanelStatus {
  const mark = row.mark
  return mark.label === CHECKED
    ? { ...mark, hint: 'Agnes checked this against its sources and it still holds.' }
    : mark
}

function SettledBy({ row }: { row: KnowledgeMemoryRow }) {
  const settled = row.item.settled_by
  if (!settled) return null
  return (
    <SidePanelSection title="Settled by">
      <p className="tw:m-0 tw:text-base">
        <AppLink href={decisionPanelHref(settled.decision_id)}>{settled.title}</AppLink>
      </p>
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        {settled.status === 'applied'
          ? 'This decision retired the item.'
          : `This decision asks for the item to be retired. Waiting on a curator for ${row.areas.join(', ') || 'this area'}.`}
      </p>
    </SidePanelSection>
  )
}

function Disagreement({ row, ctx }: { row: KnowledgeMemoryRow; ctx: MemoryPanelContext }) {
  const sides = row.item.conflicts_with
  if (sides.length === 0) return null
  const known = new Set(ctx.rows.map((r) => r.key))
  return (
    <Note tone="danger" heading="Two items disagree">
      <div className="tw:flex tw:flex-col tw:gap-3">
        {sides.map((side) => {
          const title = side.title || 'Untitled'
          return (
            <div key={`${side.kind}:${side.id}`} className="tw:flex tw:flex-col tw:gap-1">
              <strong>
                The other one:{' '}
                {side.kind === 'item' && known.has(side.id) ? (
                  <AppLink href={ctx.hrefFor(side.id)}>{title}</AppLink>
                ) : side.kind === 'proposal' ? (
                  <AppLink href={proposalPath(side.id)}>{`Waiting for review: ${title}`}</AppLink>
                ) : (
                  title
                )}
              </strong>
              <ReadMore lines={3}>{side.statement}</ReadMore>
            </div>
          )
        })}
      </div>
    </Note>
  )
}

export function MemoryPanelBody({
  row,
  ctx,
}: {
  row: KnowledgeMemoryRow
  ctx: MemoryPanelContext
}) {
  const { item } = row
  const facts: (Fact | null)[] = [
    { label: APPLIES_TO, value: appliesDetail(item) },
    { label: 'Where it came from', value: taughtIn(item.evidence_count) },
    item.checked_at && item.verification === 'verified'
      ? { label: 'Checked', value: day(item.checked_at) }
      : null,
    item.retired_at && item.state === 'retired'
      ? { label: 'Retired', value: day(item.retired_at) }
      : null,
    item.updated_at ? { label: 'Updated', value: day(item.updated_at) } : null,
  ]
  const conflict = item.disputed && item.conflicts_with.length > 0
  const waiting = item.review_proposal_id && !conflict
  return (
    <PanelBody>
      {ctx.api ? <OpenReports api={ctx.api} target={memoryReportTarget(row)} /> : null}
      {waiting ? (
        <WaitingOnYou>This item is waiting for your review in Improvement.</WaitingOnYou>
      ) : null}
      <Lead text={item.statement} title={row.title} lines={8} />
      <Disagreement row={row} ctx={ctx} />
      <FactList facts={facts.filter((f): f is Fact => f !== null)} layout="properties" />
      <SettledBy row={row} />
      {item.state === 'active' ? (
        <ReportFooter report={ctx.report} target={memoryReportTarget(row)} />
      ) : null}
    </PanelBody>
  )
}

export const memoryReportTarget = (row: KnowledgeMemoryRow): ReportTarget => ({
  type: 'memory_item',
  id: row.key,
  name: row.title,
})

function bar(
  row: KnowledgeMemoryRow,
  ctx: MemoryPanelContext,
  actions: MemoryActions,
  report?: ReportOpener,
): NonNullable<IndexAside['bar']> {
  const { item } = row
  const proposal = ctx.review?.decidable(item.review_proposal_id)
  const review: ReactNode = proposal ? (
    <Button
      type="button"
      variant="primary"
      size="small"
      disabled={ctx.review!.busy}
      onClick={() =>
        ctx.review!.approve(proposal, [
          row.title,
          ...(item.conflicts_with ?? []).map((c) => c.title ?? ''),
        ])
      }
    >
      {ctx.review!.verb(proposal)}
    </Button>
  ) : null
  return {
    ...composeBar({
      primary: review,
      menu: [
        ...(proposal
          ? [
              { label: 'Reject…', onSelect: () => ctx.review!.reject(proposal) },
              { label: 'Open the full review', href: proposalPath(proposal.id) },
            ]
          : []),
        ...memoryMenu(row, actions),
      ],
      onAsk: () => askAboutMemory(row),
      report: item.state === 'active' ? report : undefined,
      target: memoryReportTarget(row),
      fullPage: item.in_my_areas ? itemPath(row.key) : undefined,
      link: ctx.hrefFor(row.key),
    }),
  }
}

export function memoryAside({
  row,
  ctx,
  actions,
  onClose,
  report,
}: {
  row: KnowledgeMemoryRow | undefined
  ctx: MemoryPanelContext
  actions: MemoryActions
  onClose: () => void
  report?: ReportOpener
}): IndexAside {
  if (!row) return { open: false, label: 'Memory item', onClose, title: '', content: null }
  return {
    open: true,
    label: 'Memory item',
    onClose,
    title: row.title,
    lead: <KindTile kind="memory" tone="memory" size={40} />,
    subtitle: (
      <PanelMeta
        meta={row.areas.length > 0 ? `Learned · ${row.areas.join(', ')}` : 'Learned'}
        status={memoryPanelMark(row)}
      />
    ),
    focusKey: row.key,
    bar: bar(row, ctx, actions, report),
    content: <MemoryPanelBody row={row} ctx={{ ...ctx, report }} />,
  }
}
