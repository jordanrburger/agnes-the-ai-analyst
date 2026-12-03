import { Button } from '@keboola/design'
import { AppLink, DialogShell } from '../../patterns'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { useBrand } from '../../brand'
import { autopilotOn, HELD_FOR_PEOPLE } from '../improvement/autopilot'
import { CheckMark } from '../improvement/CheckMark'
import { proposalPath } from '../improvement/paths'
import { improvementApi } from '../improvement/api'
import { ApproveProposalDialog } from '../improvement/ApproveProposalDialog'
import { DecisionResultDialog } from '../improvement/DecisionResultDialog'
import { RejectDialog } from '../improvement/RejectDialog'
import type { DecisionBody, ProposalSummary } from '../improvement/types'
import { useProposalDecisions } from '../improvement/useProposalDecisions'
import { MEMORY_QUERY_KEY } from './memory'
import { TOPICS_KEY } from './useTopics'
import { pluralize } from '../../patterns/pluralize'
import { approvableHere, canOpenReview, learnedChecksOn } from './learnedChecks'

export const CURATOR_PROPOSALS_KEY = ['improvement', 'proposals', 'knowledge', 'open'] as const

export interface CuratorReview {
  pending: readonly ProposalSummary[]
  decidable: (proposalId: string | null | undefined) => ProposalSummary | undefined
  approve: (proposal: ProposalSummary, retires?: readonly string[]) => void
  verb: (proposal: ProposalSummary) => string
  reject: (proposal: ProposalSummary) => void
  busy: boolean
  dialogs: ReactNode
  checks: boolean
  canOpenReview: boolean
}

type Open = {
  kind: 'approve' | 'reject' | 'retire'
  proposal: ProposalSummary
  retires?: readonly string[]
} | null

export function reviewVerb(p: ProposalSummary): string {
  if (p.action === 'retire') return 'Retire it'
  if (p.action === 'resolve_conflict') return 'Settle the conflict'
  return 'Approve'
}

function conflictLead(p: ProposalSummary, retires: readonly string[] = []): string | undefined {
  const named = (p.conflict_items ?? []).map((c) => c.title).filter((t): t is string => !!t)
  const others = [...new Set([...named, ...retires])].filter((t) => t && t !== p.title)
  if (others.length === 0) return undefined
  return `Approving keeps this wording and retires ${others.map((t) => `“${t}”`).join(' and ')}. You can edit it first.`
}

export function useCuratorReview(
  api: ApiClient,
  enabled: boolean,
  bootstrap?: Bootstrap,
): CuratorReview {
  const client = useMemo(() => improvementApi(api), [api])
  const queryClient = useQueryClient()
  const proposals = useQuery({
    queryKey: CURATOR_PROPOSALS_KEY,
    queryFn: () => client.proposals({ status: 'open' }),
    enabled,
    staleTime: 30_000,
  })
  const domains = useQuery({
    queryKey: ['improvement', 'domains'],
    queryFn: client.domains,
    enabled,
  })
  const audiences = useQuery({
    queryKey: ['improvement', 'audiences'],
    queryFn: client.audiences,
    enabled,
  })
  const decisions = useProposalDecisions(client)
  const [open, setOpen] = useState<Open>(null)
  const byId = useMemo(
    () => new Map((proposals.data ?? []).filter((p) => p.can_decide).map((p) => [p.id, p])),
    [proposals.data],
  )
  const decide = async (proposal: ProposalSummary, body: DecisionBody) => {
    await decisions.run([proposal], body)
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: MEMORY_QUERY_KEY }),
      queryClient.invalidateQueries({ queryKey: TOPICS_KEY }),
      queryClient.invalidateQueries({ queryKey: ['memory'] }),
    ])
    setOpen(null)
  }
  const cancel = () => {
    if (!decisions.busy) setOpen(null)
  }
  const dialogs = (
    <>
      {open?.kind === 'retire' ? (
        <DialogShell
          open
          title={`Retire “${open.proposal.title}”?`}
          body="Agents stop using it. Its history and evidence stay."
          onDismiss={cancel}
          actions={
            <>
              <Button type="button" variant="invisible" onClick={cancel} disabled={decisions.busy}>
                Cancel
              </Button>
              <Button
                type="button"
                variant="danger"
                onClick={() => void decide(open.proposal, { decision: 'approve' })}
                disabled={decisions.busy}
              >
                {decisions.busy ? 'Retiring…' : 'Retire'}
              </Button>
            </>
          }
        />
      ) : null}
      {open?.kind === 'approve' ? (
        <ApproveProposalDialog
          open
          title={
            open.proposal.action === 'resolve_conflict'
              ? `Keep “${open.proposal.title}”`
              : undefined
          }
          lead={
            open.proposal.action === 'resolve_conflict'
              ? conflictLead(open.proposal, open.retires)
              : undefined
          }
          proposal={open.proposal}
          domains={domains.data ?? []}
          audiences={audiences.data ?? []}
          busy={decisions.busy}
          reach={client.reach}
          onCancel={cancel}
          onApprove={(body) => void decide(open.proposal, body)}
        />
      ) : null}
      {open?.kind === 'reject' ? (
        <RejectDialog
          open
          busy={decisions.busy}
          progress={decisions.progress}
          onCancel={cancel}
          onConfirm={(note) => void decide(open.proposal, { decision: 'reject', note })}
        />
      ) : null}
      <DecisionResultDialog report={decisions.report} onClose={decisions.closeReport} />
    </>
  )
  return {
    pending: [...byId.values()],
    decidable: (id) => (id ? byId.get(id) : undefined),
    approve: (proposal, retires) =>
      setOpen({ kind: proposal.action === 'retire' ? 'retire' : 'approve', proposal, retires }),
    verb: reviewVerb,
    reject: (proposal) => setOpen({ kind: 'reject', proposal }),
    busy: decisions.busy,
    dialogs,
    checks: learnedChecksOn(bootstrap),
    canOpenReview: canOpenReview(bootstrap),
  }
}

const ACTION_WORDS: Record<string, string> = {
  add: 'New',
  create: 'New',
  edit: 'Change',
  update: 'Change',
  retire: 'Retire',
}

export const freshProposals = (
  pending: readonly ProposalSummary[],
  itemIds: ReadonlySet<string>,
): ProposalSummary[] =>
  pending.filter(
    (p) =>
      p.target_kind === 'memory' &&
      !(p.target_id && itemIds.has(p.target_id)) &&
      !(p.conflict_item_ids ?? []).some((id) => itemIds.has(id)),
  )

const heldLead = (brand: string) =>
  `${brand} decides new knowledge on its own. These wait for a person: they name an agreed metric or term, or widen an item that is already in use.`
const lead = (brand: string) =>
  `${brand} learned these from conversations. Nothing changes until you approve.`
const checkedLead = (brand: string) =>
  `${brand} learned these from conversations and checks each one. Approve the verified ones here. Open the others in Review to edit and re-check them, or reject them.`
const checkedLeadNoReview = (brand: string) =>
  `${brand} learned these from conversations and checks each one. Approve the verified ones here. Reject the others, or wait for their checks to finish.`

function ReviewActs({ review, proposal }: { review: CuratorReview; proposal: ProposalSummary }) {
  const approve = !review.checks || approvableHere(proposal)
  return (
    <span className="knowledge-review__acts">
      {approve ? (
        <Button
          type="button"
          size="small"
          variant="secondary"
          disabled={review.busy}
          onClick={() => review.approve(proposal)}
        >
          {review.checks ? reviewVerb(proposal) : 'Approve'}
        </Button>
      ) : review.canOpenReview ? (
        <Button asChild size="small" variant="secondary">
          <AppLink href={proposalPath(proposal.id)}>Open in Review</AppLink>
        </Button>
      ) : null}
      <Button
        type="button"
        size="small"
        variant="invisible"
        disabled={review.busy}
        onClick={() => review.reject(proposal)}
      >
        Reject
      </Button>
    </span>
  )
}

export function NewToReview({
  review,
  itemIds,
}: {
  review: CuratorReview
  itemIds: ReadonlySet<string>
}) {
  const brand = useBrand()
  const fresh = freshProposals(review.pending, itemIds)
  const held = autopilotOn()
  if (fresh.length === 0) return null
  return (
    <section className="knowledge-review" aria-labelledby="knowledge-review-title">
      <h2 id="knowledge-review-title">
        {held ? HELD_FOR_PEOPLE : `${pluralize(fresh.length, 'proposal')} waiting for you`}
      </h2>
      <p className="knowledge-review__lead">
        {held
          ? heldLead(brand.full)
          : !review.checks
            ? lead(brand.full)
            : review.canOpenReview
              ? checkedLead(brand.full)
              : checkedLeadNoReview(brand.full)}
      </p>
      <ul className="topic-rows">
        {fresh.map((p) => (
          <li key={p.id} className="topic-row">
            <span className="topic-row__main">
              <span className="topic-row__title">
                {ACTION_WORDS[p.action] ? `${ACTION_WORDS[p.action]}: ` : ''}
                {p.title}
              </span>
              {p.statement ? <span className="topic-row__detail">{p.statement}</span> : null}
              {review.checks ? <CheckMark proposal={p} withReason /> : null}
            </span>
            <ReviewActs review={review} proposal={p} />
          </li>
        ))}
      </ul>
    </section>
  )
}
