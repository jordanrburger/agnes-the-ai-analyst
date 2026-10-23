import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { toast } from '../../../../patterns/toast'
import { DetailPage, StateView } from '../../../../patterns'
import { improvementApi } from '../../../../features/improvement/api'
import { DecisionDialog } from '../../../../features/improvement/DecisionDialog'
import { EditStatementDialog } from '../../../../features/improvement/EditStatementDialog'
import { statementEditMessage } from '../../../../features/improvement/edit-statement'
import {
  errorCode,
  PROPOSAL_EVALUATING,
  PROPOSAL_NOT_OPEN,
  PROPOSAL_NOT_REEVALUABLE,
  refreshAfterDecision,
  skillApplyMessage,
  STATEMENT_CHANGED,
  TARGET_NOT_ACTIVE,
} from '../../../../features/improvement/decide'
import { RejectDialog } from '../../../../features/improvement/RejectDialog'
import { SkillPublishDialog } from '../../../../features/improvement/SkillPublishDialog'
import { itemPath, proposalPath, reviewRoles } from '../../../../features/improvement/paths'
import { proposalFacets } from '../../../../features/improvement/proposal-columns'
import {
  type ProposalHandlers,
  proposalAside,
  proposalBack,
  proposalHeader,
  proposalNotes,
  proposalSections,
} from '../../../../features/improvement/proposal-sections'
import { PromoteDialog } from '../../../../features/improvement/PromoteDialog'
import { RetargetDialog } from '../../../../features/improvement/RetargetDialog'
import { RetiredTargetNote } from '../../../../features/improvement/RetiredTargetNote'
import {
  approvalAddsNewItem,
  retiredTargetApproveLabel,
} from '../../../../features/improvement/retired-target'
import {
  nextWaitingProposal,
  queuedProposalHref,
  reviewListHref,
  type ReviewSearch,
  viewSearch,
} from '../../../../features/improvement/reviewQueue'
import { listSearch } from '../../../../features/improvement/listState'
import type {
  Decision,
  DecisionBody,
  Proposal,
  PromoteBody,
  RetargetBody,
  StatementEditBody,
} from '../../../../features/improvement/types'

export const Route = createFileRoute('/admin/improvement/proposals/$proposal_id')({
  validateSearch: (raw: Record<string, unknown>): ReviewSearch => ({
    ...listSearch(raw),
    ...viewSearch(raw),
  }),
  component: ProposalRoute,
})

type Dialog = 'approve' | 'reject' | 'edit' | 'retarget' | 'promote' | null

const decisionMessage = (decision: Decision, gap: boolean): string => {
  const applied = decision.proposal.skill?.applied
  if (applied?.destination === 'store')
    return 'Submitted to the Store. It reaches people once its review passes.'
  if (applied) return 'Approved. Hand the skill to the marketplace maintainers.'
  if (decision.proposal.status === 'applied') return 'Approved and applied.'
  return gap ? 'Dismissed.' : 'Rejected.'
}

function ProposalRoute() {
  const { proposal_id } = Route.useParams()
  const search = Route.useSearch()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()
  const queryClient = useQueryClient()
  const [dialog, setDialog] = useState<Dialog>(null)

  const queryKey = ['improvement', 'proposal', proposal_id]
  const proposal = useQuery({ queryKey, queryFn: () => client.proposal(proposal_id) })
  const targetId = proposal.data?.target_id ?? null
  const gap = proposal.data?.target_kind === 'source_gap'
  const current = useQuery({
    queryKey: ['improvement', 'item', targetId],
    queryFn: () => client.item(targetId ?? ''),
    enabled: targetId !== null && proposal.data?.target_kind === 'memory',
  })
  const domains = useQuery({ queryKey: ['improvement', 'domains'], queryFn: client.domains })
  const audiences = useQuery({ queryKey: ['improvement', 'audiences'], queryFn: client.audiences })
  const isAdmin = bootstrap.user.is_admin
  const reviewHref = reviewListHref(search)

  const nextInFilter = async (current: Proposal) => {
    if (gap) return null
    const known = await queryClient.ensureQueryData({
      queryKey: ['improvement', 'domains'],
      queryFn: client.domains,
    })
    return nextWaitingProposal(
      client,
      reviewRoles(bootstrap),
      { search, facets: proposalFacets(known, isAdmin) },
      current,
    )
  }

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['improvement'] })
  const failed = (what: string) => (error: Error) => {
    if (errorCode(error) === PROPOSAL_NOT_OPEN) {
      toast('Someone decided this proposal already. Showing its current state.', 'error')
      setDialog(null)
      void refresh()
      return
    }
    if (errorCode(error) === PROPOSAL_NOT_REEVALUABLE) {
      toast(
        'The checks are already running or the proposal was decided. Showing its current state.',
        'error',
      )
      void refresh()
      return
    }
    if (errorCode(error) === STATEMENT_CHANGED) {
      toast('Someone edited this statement meanwhile. Showing the latest.', 'error')
      setDialog(null)
      void refresh()
      return
    }
    if (errorCode(error) === TARGET_NOT_ACTIVE) {
      toast('The item it changes no longer exists. Showing the latest.', 'error')
      setDialog(null)
      void refresh()
      return
    }
    if (errorCode(error) === PROPOSAL_EVALUATING) {
      toast('The checks are running. Edit the statement when they finish.', 'error')
      setDialog(null)
      void refresh()
      return
    }
    const skillMessage = skillApplyMessage(errorCode(error))
    if (skillMessage) {
      toast(skillMessage, 'error')
      void refresh()
      return
    }
    toast(`${what}: ${errorCode(error)}`, 'error')
  }

  const decide = useMutation({
    mutationFn: async (body: DecisionBody) => {
      const decision = await client.decide(proposal_id, body)
      const next = await nextInFilter(decision.proposal).catch(() => null)
      return { decision, next }
    },
    onSuccess: ({ decision, next }) => {
      setDialog(null)
      const item = decision.item
      toast(
        decisionMessage(decision, gap),
        'success',
        item
          ? {
              action: {
                label: 'View item',
                onClick: () => void navigate({ to: itemPath(item.id) }),
              },
            }
          : {},
      )
      void refreshAfterDecision(queryClient)
      if (gap || !proposal.data) return
      void navigate({
        href: next
          ? queuedProposalHref(next.id, search)
          : proposalBack(proposal.data, isAdmin, reviewHref).href,
      })
    },
    onError: (error: Error) => {
      if (errorCode(error) === STATEMENT_CHANGED) {
        void refresh()
        return
      }
      failed('Could not save the decision')(error)
    },
  })
  const requeue = useMutation({
    mutationFn: () => client.requeueChecks(proposal_id),
    onSuccess: () => {
      toast('Checks queued. The next check run evaluates it again.', 'success')
      return refresh()
    },
    onError: failed('Could not queue the checks'),
  })
  const editStatement = useMutation({
    mutationFn: (body: StatementEditBody) => client.editStatement(proposal_id, body),
    onSuccess: (result) => {
      setDialog(null)
      toast(statementEditMessage(result.checks), 'success')
      void refresh()
    },
    onError: failed('Could not save the statement'),
  })
  const retarget = useMutation({
    mutationFn: (body: RetargetBody) => client.retarget(proposal_id, body),
    onSuccess: (created) => {
      setDialog(null)
      toast('Moved to memory.', 'success')
      void refresh()
      void navigate({ to: proposalPath(created.id) })
    },
    onError: failed('Could not move it to memory'),
  })
  const promote = useMutation({
    mutationFn: (body: PromoteBody) => client.promote(proposal_id, body),
    onSuccess: (promoted) => {
      setDialog(null)
      toast('Promoted. It now waits in Review.', 'success')
      void refresh()
      if (promoted.id !== proposal_id) void navigate({ to: proposalPath(promoted.id) })
    },
    onError: failed('Could not promote it'),
  })

  const handlers: ProposalHandlers = {
    isAdmin,
    skillApply: reviewRoles(bootstrap).skillApply,
    approveLabel: proposal.data
      ? retiredTargetApproveLabel(proposal.data, current.data ?? null)
      : undefined,
    approve: () => setDialog('approve'),
    reject: () => setDialog('reject'),
    requeue: () => {
      if (!requeue.isPending) requeue.mutate()
    },
    edit: () => setDialog('edit'),
    retarget: () => setDialog('retarget'),
    promote: () => setDialog('promote'),
  }

  return (
    <DetailPage
      query={proposal}
      header={(p) => proposalHeader(p, handlers, domains.data ?? [], reviewHref)}
      notes={(p) => (
        <>
          <RetiredTargetNote proposal={p} current={current.data ?? null} />
          {proposalNotes(p, domains.data ?? [], handlers)}
        </>
      )}
      sections={(p) =>
        proposalSections(p, {
          client,
          current: current.data ?? null,
          isAdmin,
          skillApply: handlers.skillApply,
        })
      }
      aside={(p) => proposalAside(p, domains.data ?? [])}
      loading="Loading proposal"
      failed={<StateView state="failed" message="Failed to load this proposal." />}
      notFound={<StateView state="not_found" message="This proposal no longer exists." />}
    >
      {proposal.data && (
        <>
          {dialog === 'approve' && proposal.data.skill && (
            <SkillPublishDialog
              skill={proposal.data.skill}
              audiences={audiences.data ?? []}
              busy={decide.isPending}
              onCancel={() => setDialog(null)}
              onApprove={(body) => decide.mutate(body)}
            />
          )}
          {dialog === 'approve' && !proposal.data.skill && (
            <DecisionDialog
              open
              proposal={proposal.data}
              domains={domains.data ?? []}
              audiences={audiences.data ?? []}
              busy={decide.isPending}
              asNewItem={approvalAddsNewItem(proposal.data, current.data ?? null)}
              onCancel={() => setDialog(null)}
              onApprove={(body) => decide.mutate(body)}
            />
          )}
          {dialog === 'edit' && (
            <EditStatementDialog
              proposal={proposal.data}
              busy={editStatement.isPending}
              canDiscardOriginal={isAdmin}
              onCancel={() => setDialog(null)}
              onSave={(body) => editStatement.mutate(body)}
            />
          )}
          {proposal.data.target_kind === 'source_gap' && (
            <PromoteDialog
              open={dialog === 'promote'}
              proposal={proposal.data}
              domains={domains.data ?? []}
              busy={promote.isPending}
              onCancel={() => setDialog(null)}
              onPromote={(body) => promote.mutate(body)}
            />
          )}
          {proposal.data.target_kind === 'semantic_model' && (
            <RetargetDialog
              open={dialog === 'retarget'}
              proposal={proposal.data}
              domains={domains.data ?? []}
              busy={retarget.isPending}
              onCancel={() => setDialog(null)}
              onMove={(body) => retarget.mutate(body)}
            />
          )}
        </>
      )}
      <RejectDialog
        open={dialog === 'reject'}
        gap={gap}
        skill={proposal.data?.target_kind === 'skill'}
        busy={decide.isPending}
        onCancel={() => setDialog(null)}
        onConfirm={(note) => decide.mutate({ decision: 'reject', note })}
      />
    </DetailPage>
  )
}
