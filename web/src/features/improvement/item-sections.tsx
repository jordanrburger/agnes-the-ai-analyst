import type { UseQueryResult } from '@tanstack/react-query'
import {
  AppLink,
  FactList,
  FactStrip,
  IndexBody,
  LoadFailed,
  Note,
  StateView,
  type Column,
  type DetailHeader,
  type DetailSection,
  Timestamp,
  type OverflowMenuItem,
} from '../../patterns'
import type { ImprovementApi } from './api'
import { agnesDecision, autopilotOn } from './autopilot'
import { ChecksList } from './checks'
import { ConversationLink } from './ConversationLink'
import { EvidenceTable } from './evidence'
import { DomainCell } from './DomainCell'
import { ITEM_VERIFICATION_LABELS, label } from './format'
import { disputingProposal } from './item-open-proposals'
import { PersonName } from './PersonName'
import { ReachCell } from './ReachCell'
import { RetiredBy } from './RetiredBy'
import { StatementBody } from './StatementBody'
import { CONFLICTS_PATH, ITEMS_PATH, proposalPath } from './paths'
import type { Domain, ItemDetail, Proposal, Revision, Usage, UsageResponse } from './types'
import { currentBrand } from '../../brand'

function failingNote(item: ItemDetail) {
  if (!item.failing_proposal_id || item.status !== 'active') return null
  return (
    <Note
      tone="warn"
      heading="Its check stopped passing"
      actions={[{ label: 'Open the proposal', href: proposalPath(item.failing_proposal_id) }]}
    >
      A proposal in Review asks someone to revise or retire this item. Agents still receive it as it
      is.
    </Note>
  )
}

export function itemNotes(item: ItemDetail) {
  if (!item.disputed || item.status !== 'active') return failingNote(item)
  const conflict = disputingProposal(item.open_proposals)
  return (
    <Note
      tone="warn"
      heading="A newer statement contradicts this item"
      actions={[
        { label: 'Open the conflict', href: conflict ? proposalPath(conflict.id) : CONFLICTS_PATH },
      ]}
    >
      Agents receive it marked as disputed until someone decides which statement holds.
    </Note>
  )
}

function retirementFacts(item: ItemDetail) {
  const retirement = item.retirement
  if (!retirement) return []
  return [
    { label: 'Retired by', value: <RetiredBy retirement={retirement} /> },
    ...(retirement.note ? [{ label: 'Why', value: retirement.note }] : []),
  ]
}

export function itemHeader(item: ItemDetail, onRetire: () => void): DetailHeader {
  const menu: OverflowMenuItem[] =
    item.status === 'active' ? [{ label: 'Retire', danger: true, onSelect: onRetire }] : []
  return {
    eyebrow: 'Memory item',
    title: item.title,
    back: { href: ITEMS_PATH, label: 'Company memory' },
    status: {
      label: item.status === 'active' ? 'Active' : 'Retired',
      tone: item.status === 'active' ? 'ready' : 'stopped',
    },
    facts: [
      { label: 'Revision', value: String(item.revision) },
      { label: 'Verification', value: label(ITEM_VERIFICATION_LABELS, item.verification) },
      { label: 'Updated', value: <Timestamp value={item.updated_at} /> },
      ...retirementFacts(item),
    ],
    menu: menu.length ? menu : undefined,
  }
}

const revisionColumns = (isAdmin: boolean): Column<Revision>[] => [
  { id: 'revision', header: 'Revision', cell: (row) => row.revision },
  { id: 'statement', header: 'Statement', cell: (row) => row.statement },
  {
    id: 'proposal',
    header: 'Proposal',
    cell: (row) =>
      row.proposal_id ? <AppLink href={proposalPath(row.proposal_id)}>Open</AppLink> : '–',
  },
  {
    id: 'by',
    header: 'By',
    cell: (row) =>
      row.created_by ? (
        <PersonName userId={row.created_by} name={row.created_by_name} isAdmin={isAdmin} />
      ) : (
        'Policy'
      ),
  },
  { id: 'when', header: 'When', cell: (row) => <Timestamp value={row.created_at} /> },
]

const NO_USAGE = 'No conversation has used this item yet.'

const OUTCOMES: Record<string, string> = { true: 'Succeeded', false: 'Did not succeed' }

const USAGE_COLUMNS: Column<Usage>[] = [
  {
    id: 'conversation',
    header: 'Conversation',
    cell: (row) => (
      <ConversationLink source={row.source} threadId={row.thread_id} url={row.conversation_url} />
    ),
  },
  {
    id: 'kind',
    header: 'How',
    cell: (row) => (row.kind === 'delivered' ? 'Delivered' : 'Retrieved'),
  },
  { id: 'revision', header: 'Revision', cell: (row) => row.revision },
  {
    id: 'outcome',
    header: 'Outcome',
    cell: (row) =>
      row.task_succeeded === null ? 'Not analysed' : (OUTCOMES[String(row.task_succeeded)] ?? ''),
  },
  { id: 'when', header: 'First seen', cell: (row) => <Timestamp value={row.first_seen_at} /> },
]

function usageBody(usage: UseQueryResult<UsageResponse>) {
  if (usage.isPending) return <StateView state="loading" message="Loading usage" />
  if (usage.isError) return <LoadFailed what="the usage" query={usage} />
  const { totals, usage: rows } = usage.data
  if (totals.conversations === 0) return <StateView state="empty" message={NO_USAGE} />
  return (
    <>
      <FactStrip
        label="Usage totals"
        facts={[
          { label: 'Conversations', value: totals.conversations },
          { label: 'Delivered', value: totals.delivered },
          { label: 'Retrieved', value: totals.retrieved },
          {
            label: 'Succeeded',
            value: `${totals.succeeded} of ${totals.with_facets}`,
            hint: 'Of the conversations session analysis has looked at',
          },
        ]}
      />
      <IndexBody
        columns={USAGE_COLUMNS}
        rows={rows}
        rowKey={(row) => `${row.source}/${row.thread_id}/${row.revision}/${row.kind}`}
        state={rows.length ? 'ready' : 'empty'}
        messages={{ loading: null, empty: NO_USAGE }}
      />
    </>
  )
}

export function itemSections(
  item: ItemDetail,
  ctx: { client: ImprovementApi; usage: UseQueryResult<UsageResponse>; isAdmin: boolean },
): DetailSection[] {
  return [
    {
      id: 'statement',
      title: 'Statement',
      body: <StatementBody statement={item.statement} />,
    },
    {
      id: 'revisions',
      title: 'Revisions',
      body: (
        <IndexBody
          columns={revisionColumns(ctx.isAdmin)}
          rows={item.revisions}
          rowKey={(row) => String(row.revision)}
          state={item.revisions.length ? 'ready' : 'empty'}
          messages={{ loading: null, empty: 'No revisions you can see.' }}
        />
      ),
    },
    {
      id: 'evidence',
      title: 'Evidence',
      body: (
        <EvidenceTable
          rows={item.evidence}
          empty="No evidence you can see."
          isAdmin={ctx.isAdmin}
        />
      ),
    },
    ...(autopilotOn()
      ? []
      : [
          {
            id: 'checks',
            title: 'Checks',
            body: (
              <ChecksList
                client={ctx.client}
                params={{ item_id: item.id }}
                emptyText="This item has no checks."
              />
            ),
          },
        ]),
    { id: 'usage', title: 'Usage', body: usageBody(ctx.usage) },
  ]
}

export interface ItemOrigin {
  proposal:
    | Pick<Proposal, 'decided_by' | 'decided_by_name' | 'decision_note' | 'status'>
    | undefined
  failed: boolean
}

function originFacts(origin: ItemOrigin | undefined) {
  if (!origin) return []
  if (origin.failed) return [{ label: 'Decided by', value: 'Could not load who decided it.' }]
  const decision = origin.proposal ? agnesDecision(origin.proposal) : null
  if (!origin.proposal || !decision) return []
  const brand = currentBrand().full
  return [
    { label: 'Decided by', value: origin.proposal.decided_by_name ?? brand },
    ...(decision.reason ? [{ label: `${brand}'s reason`, value: decision.reason }] : []),
  ]
}

export function itemAside(
  item: ItemDetail,
  domains: Domain[],
  origin?: ItemOrigin,
): DetailSection[] {
  return [
    {
      id: 'facts',
      title: 'Details',
      body: (
        <FactList
          facts={[
            {
              label: 'Reaches',
              value: (
                <ReachCell
                  shared={item.shared_with}
                  domains={domains}
                  retired={item.status !== 'active'}
                />
              ),
            },
            ...(autopilotOn()
              ? []
              : [
                  {
                    label: 'Domain',
                    value: (
                      <DomainCell
                        domainIds={item.domain_ids}
                        unsharedIds={item.shared_with.unshared_domains}
                        domains={domains}
                      />
                    ),
                  },
                ]),
            ...originFacts(origin),
            ...(item.entities.length
              ? [{ label: 'Entities', value: item.entities.join(', ') }]
              : []),
          ]}
        />
      ),
    },
  ]
}
