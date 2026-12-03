import { autopilotOn } from '../../../../features/improvement/autopilot'
import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { toast } from '../../../../patterns/toast'
import { DetailPage, LoadFailed, StateView } from '../../../../patterns'
import { improvementApi } from '../../../../features/improvement/api'
import { ApproveProposalDialog } from '../../../../features/improvement/ApproveProposalDialog'
import { approvedText } from '../../../../features/improvement/effects'
import { approveHeldBack, heldBackSentence } from '../../../../features/improvement/approveHeldBack'
import { EditStatementDialog } from '../../../../features/improvement/EditStatementDialog'
import { MergeDialog } from '../../../../features/improvement/MergeDialog'
import { allWaiting, mergeMessage, mergeTargets } from '../../../../features/improvement/merge'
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
import { PassToOwnersDialog } from '../../../../features/improvement/PassToOwnersDialog'
import { SkillPublishDialog } from '../../../../features/improvement/SkillPublishDialog'
import {
  businessOwnerRoutingOn,
  itemPath,
  proposalPath,
  reviewRoles,
  teamHintOn,
} from '../../../../features/improvement/paths'
import { reviewKinds } from '../../../../features/improvement/proposalList'
import { reviewFacets } from '../../../../features/improvement/review-facets'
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
import { SameItemNote } from '../../../../features/improvement/SameItemNote'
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
import { listSearch } from '../../../../patterns/listState'
import { useFormSections } from '../../../../patterns/FormPage'
import { decisionRequestsApi, requestErrorText } from '../../../../features/decisions/requests'
import {
  type ConflictChoiceValue,
  ConflictNotes,
  conflictState,
  isSettledConflict,
  openConflictRequestId,
  settleSection,
} from '../../../../features/improvement/conflict-sections'
import type {
  Decision,
  DecisionBody,
  MergeBody,
  Proposal,
  PromoteBody,
  RetargetBody,
  StatementEditBody,
} from '../../../../features/improvement/types'
import { useValidatedSearch } from '../../../../useValidatedSearch'

export const Route = createFileRoute('/admin/improvement/proposals/$proposal_id')({
  validateSearch: (raw: Record<string, unknown>): ReviewSearch => ({
    ...listSearch(raw),
    ...viewSearch(raw),
  }),
  component: ProposalRoute,
})

type Dialog = 'approve' | 'reject' | 'edit' | 'retarget' | 'promote' | 'merge' | 'pass' | null

const settleErrorText = (error: unknown): string => {
  const code = errorCode(error as Error)
  if (code === STATEMENT_CHANGED)
    return 'Someone changed the new statement meanwhile. Read it again before you pick.'
  if (code === PROPOSAL_NOT_OPEN) return 'Someone settled this already. Showing its current state.'
  return requestErrorText(error)
}

const decisionMessage = (
  decision: Decision,
  before: Proposal | undefined,
  body: DecisionBody,
  gap: boolean,
): string => {
  const applied = decision.proposal.skill?.applied
  if (applied?.destination === 'store')
    return 'Submitted to the Store. It reaches people once its review passes.'
  if (applied) return 'Approved. Hand the skill to the marketplace maintainers.'
  if (decision.proposal.status === 'applied') return approvedText(before ?? decision.proposal, body)
  return gap ? 'Dismissed.' : 'Rejected.'
}

function ProposalRoute() {
  const { proposal_id } = Route.useParams()
  const search = useValidatedSearch(Route)
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const requests = useMemo(() => decisionRequestsApi(api), [api])
  const forms = useFormSections()
  const navigate = Route.useNavigate()
  const queryClient = useQueryClient()
  const [dialog, setDialog] = useState<Dialog>(null)

  const queryKey = ['improvement', 'proposal', proposal_id]
  const proposal = useQuery({ queryKey, queryFn: () => client.proposal(proposal_id) })
  const targetId =
    (proposal.data && isSettledConflict(proposal.data)
      ? proposal.data.effects?.result?.item_id
      : null) ??
    proposal.data?.target_id ??
    null
  const gap = proposal.data?.target_kind === 'source_gap'
  const current = useQuery({
    queryKey: ['improvement', 'item', targetId],
    queryFn: () => client.item(targetId ?? ''),
    enabled: targetId !== null && proposal.data?.target_kind === 'memory',
  })
  const requestId = proposal.data ? openConflictRequestId(proposal.data) : null
  const conflictRequest = useQuery({
    queryKey: ['decision-requests', 'detail', requestId],
    queryFn: () => requests.detail(requestId ?? ''),
    enabled: requestId !== null,
    retry: false,
  })
  const conflict = proposal.data
    ? conflictState(
        proposal.data,
        current.data ?? null,
        conflictRequest.data ?? null,
        conflictRequest.isError,
      )
    : null
  const requestPending = requestId !== null && conflictRequest.isPending
  const page = {
    data: requestPending ? undefined : proposal.data,
    isPending: proposal.isPending || requestPending,
    isError: proposal.isError,
    error: proposal.error,
    refetch: proposal.refetch,
  }
  const domains = useQuery({ queryKey: ['improvement', 'domains'], queryFn: client.domains })
  const audiences = useQuery({ queryKey: ['improvement', 'audiences'], queryFn: client.audiences })
  const waiting = useQuery({
    queryKey: ['improvement', 'proposals', 'open'],
    queryFn: () => allWaiting(client),
    enabled: dialog === 'merge',
  })
  const isAdmin = bootstrap.user.is_admin
  const checksLead = !autopilotOn(bootstrap) && bootstrap.switches?.learned_check_results === true
  const reviewHref = reviewListHref(search)

  const nextInFilter = async (current: Proposal) => {
    if (gap) return null
    const known = await queryClient.ensureQueryData({
      queryKey: ['improvement', 'domains'],
      queryFn: client.domains,
    })
    const roles = reviewRoles(bootstrap)
    const facets = reviewFacets(known, reviewKinds(roles), 'open', undefined, 'status')
    return nextWaitingProposal(client, roles, { search, facets }, current)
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
      return { decision, next, body }
    },
    onSuccess: ({ decision, next, body }) => {
      setDialog(null)
      const item = decision.item
      toast(
        decisionMessage(decision, proposal.data, body, gap),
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
      void client.refreshRail()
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
  const settle = async (choice: ConflictChoiceValue, why: string | null) => {
    try {
      if (requestId && conflict?.viaRequest)
        await requests.decide(requestId, { memory_conflict_choice: choice, rationale: why })
      else if (choice === 'new')
        await client.decide(proposal_id, {
          decision: 'approve',
          note: why,
          expected_statement: proposal.data?.statement,
          expected_title: proposal.data?.title,
        })
      else await client.decide(proposal_id, { decision: 'reject', note: why })
    } catch (error) {
      void refresh()
      throw new Error(settleErrorText(error), { cause: error })
    }
    toast(
      choice === 'new'
        ? 'Settled. The Brain now says the new statement.'
        : 'Settled. The Brain keeps what it said.',
      'success',
    )
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['improvement'] }),
      queryClient.invalidateQueries({ queryKey: ['decision-requests'] }),
      queryClient.invalidateQueries({ queryKey: ['decisions'] }),
    ])
    void client.refreshRail()
  }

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

  const merge = useMutation({
    mutationFn: ({ keepId, body }: { keepId: string; body: MergeBody }) =>
      client.merge(keepId, body),
    onSuccess: (result) => {
      setDialog(null)
      toast(mergeMessage(result.checks), 'success')
      void refresh()
      void navigate({ to: proposalPath(result.proposal.id) })
    },
    onError: failed('Could not merge the proposals'),
  })

  const cosign = useMutation({
    mutationFn: (domainId: string) => client.cosign(proposal_id, domainId),
    onSuccess: () => {
      toast('Co-signed. An admin sees it when deciding.', 'success')
      return refresh()
    },
    onError: failed('Could not co-sign it'),
  })

  const passToOwners = useMutation({
    mutationFn: (reason: string) => client.passToOwners(proposal_id, reason),
    onSuccess: () => {
      setDialog(null)
      toast('Sent to the Decision Owners. They see it first.', 'success')
      return refresh()
    },
    onError: failed('Could not send it to the Decision Owners'),
  })

  const handlers: ProposalHandlers = {
    isAdmin,
    skillApply: reviewRoles(bootstrap).skillApply,
    curatedDomainIds: reviewRoles(bootstrap).curatedDomainIds,
    cosign: (domainId) => {
      if (!cosign.isPending) cosign.mutate(domainId)
    },
    passToOwners:
      businessOwnerRoutingOn(bootstrap) && !isAdmin ? () => setDialog('pass') : undefined,
    approveLabel: proposal.data
      ? retiredTargetApproveLabel(proposal.data, current.data ?? null)
      : undefined,
    holdApprove: checksLead && proposal.data ? approveHeldBack(proposal.data) : false,
    approve: () => setDialog('approve'),
    reject: () => setDialog('reject'),
    requeue: () => {
      if (!requeue.isPending) requeue.mutate()
    },
    edit: () => setDialog('edit'),
    retarget: () => setDialog('retarget'),
    promote: () => setDialog('promote'),
    merge: () => setDialog('merge'),
  }

  return (
    <DetailPage
      query={page}
      header={(p) => proposalHeader(p, handlers, domains.data ?? [], reviewHref, conflict)}
      notes={(p) => (
        <>
          <RetiredTargetNote proposal={p} current={current.data ?? null} />
          <SameItemNote proposal={p} current={current.data ?? null} />
          {conflict && (
            <ConflictNotes
              state={conflict}
              failed={conflictRequest.isError ? conflictRequest : null}
            />
          )}
          {proposalNotes(p, domains.data ?? [], handlers, conflict)}
        </>
      )}
      sections={(p) =>
        proposalSections(p, {
          client,
          current: current.data ?? null,
          isAdmin,
          skillApply: handlers.skillApply,
          settle: conflict ? settleSection(p, conflict, forms, settle) : null,
        })
      }
      aside={(p) =>
        proposalAside(p, domains.data ?? [], {
          skillApply: handlers.skillApply,
          showHint: teamHintOn(bootstrap),
        })
      }
      loading="Loading proposal"
      failed={<LoadFailed what="this proposal" query={proposal} />}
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
            <ApproveProposalDialog
              open
              proposal={proposal.data}
              domains={domains.data ?? []}
              audiences={audiences.data ?? []}
              busy={decide.isPending}
              asNewItem={approvalAddsNewItem(proposal.data, current.data ?? null)}
              {...(handlers.holdApprove
                ? { title: 'Approve anyway', lead: heldBackSentence(proposal.data) }
                : {})}
              reach={client.reach}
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
          {dialog === 'merge' && (
            <MergeDialog
              proposal={proposal.data}
              targets={waiting.data ? mergeTargets(proposal.data, waiting.data) : undefined}
              busy={merge.isPending}
              onCancel={() => setDialog(null)}
              onMerge={(keepId, body) => merge.mutate({ keepId, body })}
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
      {forms.guard}
      <PassToOwnersDialog
        open={dialog === 'pass'}
        busy={passToOwners.isPending}
        onCancel={() => setDialog(null)}
        onConfirm={(reason) => passToOwners.mutate(reason)}
      />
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
