import { Button } from '@keboola/design'
import {
  AppLink,
  FactList,
  Note,
  type DetailHeader,
  type DetailSection,
  Timestamp,
  type OverflowMenuItem,
} from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import { canOpenAccess } from './access'
import type { ImprovementApi } from './api'
import { checkState } from './check-state'
import { agnesDecision, autopilotOn, HELD_FOR_PEOPLE } from './autopilot'
import { heldFacts } from './held'
import { CheckMark } from './CheckMark'
import { ChecksList, evaluationFacts } from './checks'
import { DomainCell } from './DomainCell'
import { EvidenceTable } from './evidence'
import { canEditStatement } from './edit-statement'
import { nextStepNoteActions } from './next-step-action'
import { cosignableDomain, cosignText } from './cosign'
import {
  domainLabel,
  evidenceCountsText,
  label,
  proposalChange,
  SIGNAL_LABELS,
  STATUS_LABELS,
  statusTone,
  WAITING_STATUSES,
  whyText,
} from './format'
import { StatementBody } from './StatementBody'
import { FINDINGS_PATH, itemPath, proposalPath, SOURCE_GAPS_PATH } from './paths'
import { proposalTitle } from './proposal-columns'
import { reachNote } from './audience-hint'
import { AudienceHintNote } from './AudienceHintNote'
import {
  type ConflictState,
  isSettledConflict,
  SettledConflictNote,
  settledConflictSection,
} from './conflict-sections'
import { personReach, ProposalReachCell, ReachCell } from './ReachCell'
import { RetiredItems } from './RetiredItems'
import { movedToMemory } from './effects'
import { SemanticEditChange } from './SemanticEditChange'
import type { Domain, Item, Proposal, ProposalTopicFinding, SkillProposal } from './types'
import { decidedByText, viewerNextStep } from './who-decides'
import { pluralWord } from '../../patterns/pluralize'
import { currentBrand } from '../../brand'

const REEVALUABLE = ['unverified', 'verified']

export interface ProposalHandlers {
  isAdmin: boolean
  skillApply?: boolean
  curatedDomainIds?: readonly string[]
  cosign?: (domainId: string) => void
  passToOwners?: () => void
  approveLabel?: string
  holdApprove?: boolean
  approve: () => void
  reject: () => void
  requeue: () => void
  edit: () => void
  retarget: () => void
  promote: () => void
  merge: () => void
}

export function isOpen(proposal: Proposal): boolean {
  return WAITING_STATUSES.includes(proposal.status)
}

function rejectButton(proposal: Proposal, handlers: ProposalHandlers) {
  const gap = proposal.target_kind === 'source_gap'
  return (
    <Button variant="secondary" onClick={handlers.reject}>
      {gap ? 'Dismiss' : 'Reject'}
    </Button>
  )
}

function cosignButton(proposal: Proposal, handlers: ProposalHandlers, domains: Domain[]) {
  const domainId = cosignableDomain(proposal, handlers.curatedDomainIds ?? [])
  const cosign = handlers.cosign
  if (!domainId || !cosign) return undefined
  return (
    <Button onClick={() => cosign(domainId)}>
      Looks right for {domainLabel(domains, domainId)}
    </Button>
  )
}

const SKILL_DECIDABLE = ['unverified', 'verified']

function headerActions(proposal: Proposal, handlers: ProposalHandlers): Set<'approve' | 'reject'> {
  const shown = new Set<'approve' | 'reject'>()
  if (!isOpen(proposal) || !proposal.can_decide) return shown
  shown.add('reject')
  if (proposal.target_kind === 'skill') {
    if (handlers.skillApply && SKILL_DECIDABLE.includes(proposal.status)) shown.add('approve')
  } else if (proposal.target_kind !== 'source_gap' && !handlers.holdApprove) shown.add('approve')
  return shown
}

function primaryButton(proposal: Proposal, handlers: ProposalHandlers, domains: Domain[]) {
  if (proposal.target_kind === 'skill')
    return handlers.skillApply &&
      proposal.can_decide &&
      SKILL_DECIDABLE.includes(proposal.status) ? (
      <Button onClick={handlers.approve}>Approve…</Button>
    ) : undefined
  if (proposal.target_kind !== 'source_gap')
    return proposal.can_decide ? (
      handlers.holdApprove ? undefined : (
        <Button onClick={handlers.approve}>{handlers.approveLabel ?? 'Approve'}</Button>
      )
    ) : (
      cosignButton(proposal, handlers, domains)
    )
  return proposal.gap_kind === 'fix' ? undefined : (
    <Button onClick={handlers.promote}>Promote</Button>
  )
}

export const proposalBack = (
  proposal: Proposal,
  isAdmin: boolean,
  reviewHref: string,
): { href: string; label: string } => {
  const gap = proposal.target_kind === 'source_gap'
  if (gap && isAdmin) return { href: SOURCE_GAPS_PATH, label: 'Source gaps' }
  if (gap || proposal.evidence_withheld) return { href: '/metric-catalog', label: 'Metrics' }
  return { href: reviewHref, label: 'Review' }
}

const CONFLICT_EYEBROW = 'Contradiction in the Brain'

function conflictHeader(
  proposal: Proposal,
  conflict: ConflictState,
  handlers: ProposalHandlers,
  reviewHref: string,
): DetailHeader {
  return {
    eyebrow: CONFLICT_EYEBROW,
    title: conflict.sides.question,
    back: proposalBack(proposal, handlers.isAdmin, reviewHref),
    status: conflict.canSettle ? { label: 'Needs you', tone: 'needs-you' } : undefined,
  }
}

export function proposalHeader(
  proposal: Proposal,
  handlers: ProposalHandlers,
  domains: Domain[],
  reviewHref: string,
  conflict: ConflictState | null = null,
): DetailHeader {
  if (conflict) return conflictHeader(proposal, conflict, handlers, reviewHref)
  if (proposal.content_hidden)
    return {
      eyebrow: 'Improvement proposal',
      title: proposalTitle(proposal),
      back: proposalBack(proposal, handlers.isAdmin, reviewHref),
      status: { label: label(STATUS_LABELS, proposal.status), tone: statusTone(proposal.status) },
    }
  if (isSettledConflict(proposal))
    return {
      eyebrow: CONFLICT_EYEBROW,
      title: proposalTitle(proposal),
      back: proposalBack(proposal, handlers.isAdmin, reviewHref),
      status: { label: 'Decided', tone: 'ready' },
    }
  const open = isOpen(proposal)
  const semantic = proposal.target_kind === 'semantic_model'
  const gap = proposal.target_kind === 'source_gap'
  const step = gap
    ? null
    : viewerNextStep(proposal, domains, canOpenAccess({ is_admin: handlers.isAdmin }))
  const requeueIsRecommended = step?.action?.kind === 'requeue'
  const editIsRecommended = step?.secondaryAction?.kind === 'edit'
  const menu: OverflowMenuItem[] = []
  if (open && proposal.can_decide && handlers.holdApprove)
    menu.push({ label: 'Approve anyway', onSelect: handlers.approve })
  if (canEditStatement(proposal) && !editIsRecommended)
    menu.push({ label: 'Edit statement', onSelect: handlers.edit })
  if (
    (proposal.target_kind === 'memory' ||
      (proposal.target_kind === 'skill' && handlers.skillApply === true)) &&
    REEVALUABLE.includes(proposal.status) &&
    !autopilotOn() &&
    !requeueIsRecommended
  )
    menu.push({ label: 'Re-run checks', onSelect: handlers.requeue })
  if (semantic && open && handlers.isAdmin)
    menu.push({ label: 'Move to memory', onSelect: handlers.retarget })
  if (proposal.can_merge) menu.push({ label: 'Merge into…', onSelect: handlers.merge })
  if (
    open &&
    proposal.target_kind === 'memory' &&
    proposal.can_decide &&
    !proposal.passed_to_owners &&
    handlers.passToOwners
  )
    menu.push({ label: 'Ask the Decision Owners…', onSelect: handlers.passToOwners })
  return {
    eyebrow: gap ? 'Source gap' : 'Improvement proposal',
    title: proposalTitle(proposal),
    subtitle: proposalChange(proposal, true),
    back: proposalBack(proposal, handlers.isAdmin, reviewHref),
    status: movedToMemory(proposal)
      ? { label: 'Moved to memory', tone: 'stopped' }
      : {
          label: proposal.held_for_people ? HELD_FOR_PEOPLE : label(STATUS_LABELS, proposal.status),
          tone: proposal.held_for_people ? 'needs-you' : statusTone(proposal.status),
        },
    primaryAction: open ? primaryButton(proposal, handlers, domains) : undefined,
    secondaryAction: open && proposal.can_decide ? rejectButton(proposal, handlers) : undefined,
    menu: menu.length ? menu : undefined,
  }
}

export function proposalNotes(
  proposal: Proposal,
  domains: Domain[],
  handlers: ProposalHandlers,
  conflict: ConflictState | null = null,
) {
  if (conflict || proposal.content_hidden) return null
  if (isSettledConflict(proposal)) return <SettledConflictNote proposal={proposal} />
  const agnes = agnesDecision(proposal)
  const inHeader = headerActions(proposal, handlers)
  const step =
    proposal.target_kind === 'source_gap'
      ? null
      : viewerNextStep(proposal, domains, canOpenAccess({ is_admin: handlers.isAdmin }))
  const actions = step
    ? nextStepNoteActions(step, {
        isAdmin: handlers.isAdmin,
        canDecide: proposal.can_decide,
        canEdit: canEditStatement(proposal),
        holdApprove: handlers.holdApprove,
        inHeader,
        approve: handlers.approve,
        reject: handlers.reject,
        edit: handlers.edit,
        requeue: handlers.requeue,
      })
    : []
  const repeatsHeader =
    step?.obvious === true &&
    actions.length === 0 &&
    step.action !== undefined &&
    step.action.kind !== 'link' &&
    inHeader.has(step.action.kind as 'approve' | 'reject')
  return (
    <>
      {step && !repeatsHeader && (
        <Note
          tone={step.href ? 'warn' : 'neutral'}
          heading={step.detail ? `Next step: ${step.label}` : undefined}
          actions={actions.length > 0 ? actions : undefined}
        >
          {step.detail ?? `Next step: ${step.label}`}
        </Note>
      )}
      {proposal.target_kind === 'source_gap' &&
        (proposal.gap_kind === 'fix' ? (
          <Note tone="neutral">
            A fix to make, found in conversation. It is never promoted into memory: whoever it went
            to makes the fix and dismisses it.
          </Note>
        ) : (
          <Note tone="neutral">
            A source gap found in conversation. It enters Review only when an admin promotes it,
            into memory or the semantic layer.
          </Note>
        ))}
      {isOpen(proposal) && proposal.passed_to_owners && (
        <Note tone="neutral" heading="Waiting for the Decision Owners">
          A curator asked the people who decide for this area to decide it: “
          {proposal.passed_to_owners.reason}”. It is not approved automatically while it waits.
        </Note>
      )}
      {proposal.retargeted_from && (
        <Note tone="neutral">
          Moved over from the semantic layer. Only admins see this proposal, because its evidence
          may quote conversations about data a domain's owners cannot read.
        </Note>
      )}
      {proposal.promoted_from_source_gap && (
        <Note tone="neutral">
          Promoted from Source gaps. Only admins see this proposal, because its evidence may quote
          conversations about data a domain's owners cannot read.
        </Note>
      )}
      {proposal.status === 'merged' && proposal.merged_into && (
        <Note tone="neutral" heading="Merged into another proposal">
          Its knowledge and evidence now wait in one proposal, so this one is never approved or
          delivered. <AppLink href={proposalPath(proposal.merged_into)}>Open that proposal</AppLink>
        </Note>
      )}
      {movedToMemory(proposal) && (
        <Note tone="neutral" heading="Moved to company memory">
          {proposal.decided_by_name ?? 'An admin'} moved this to company memory; an admin decides it
          there.{' '}
          {proposal.effects?.moved_to && (
            <AppLink href={proposalPath(proposal.effects.moved_to)}>Open that proposal</AppLink>
          )}
        </Note>
      )}
      {!agnes &&
        proposal.decision_note &&
        proposal.status !== 'merged' &&
        !movedToMemory(proposal) && (
          <Note tone="neutral" heading="Decision note">
            {proposal.decision_note}
          </Note>
        )}
    </>
  )
}

function originalFact(proposal: Proposal) {
  return proposal.original_statement
    ? [
        {
          label: 'Originally proposed',
          value: <StatementBody statement={proposal.original_statement} />,
        },
      ]
    : []
}

function retireSection(proposal: Proposal, current: Item | null): DetailSection {
  return {
    id: 'statement',
    title: 'Statement',
    body: (
      <FactList
        layout="columns"
        facts={[
          {
            label: 'Removed from company memory',
            value: <StatementBody statement={current?.statement ?? proposal.statement} />,
          },
        ]}
      />
    ),
    footer: current ? <AppLink href={itemPath(current.id)}>Open the item</AppLink> : undefined,
  }
}

function statementSection(proposal: Proposal, current: Item | null): DetailSection {
  if (proposal.effects && proposal.action === 'retire') return retireSection(proposal, current)
  const original = proposal.original_statement
  return {
    id: 'statement',
    title: 'Statement',
    body: current ? (
      <FactList
        layout="columns"
        facts={[
          {
            label: current.status === 'active' ? 'Now' : 'Retired item',
            value: <StatementBody statement={current.statement} />,
          },
          { label: 'Proposed', value: <StatementBody statement={proposal.statement} /> },
          ...originalFact(proposal),
        ]}
      />
    ) : original ? (
      <FactList
        layout="columns"
        facts={[
          { label: 'Statement', value: <StatementBody statement={proposal.statement} /> },
          ...originalFact(proposal),
        ]}
      />
    ) : (
      <StatementBody statement={proposal.statement} />
    ),
    footer: current ? (
      <AppLink href={itemPath(current.id)}>
        {current.status === 'active' ? 'Open the current item' : 'Open the retired item'}
      </AppLink>
    ) : undefined,
  }
}

function hiddenSection(): DetailSection {
  return {
    id: 'statement',
    title: 'Statement',
    body: (
      <Note tone="neutral">
        Brain Score found this answering as a person you may not view as, so its wording, evidence
        and checks are hidden and you can&apos;t decide it. An admin who may view as that person
        decides it.
      </Note>
    ),
  }
}

function semanticSection(proposal: Proposal): DetailSection | null {
  const edit = proposal.semantic
  if (!edit) return null
  return {
    id: 'semantic',
    title: 'Semantic layer edit',
    body: <SemanticEditChange action={proposal.action} edit={edit} />,
  }
}

function checksSection(proposal: Proposal, client: ImprovementApi): DetailSection | null {
  if (proposal.target_kind !== 'memory' && proposal.target_kind !== 'skill') return null
  if (autopilotOn()) return null
  if (proposal.effects && proposal.action === 'retire') return null
  const evaluation = proposal.verification
  return {
    id: 'checks',
    title: 'Checks',
    meta: evaluation ? undefined : <CheckMark proposal={proposal} />,
    body: (
      <>
        {evaluation && (
          <FactList layout="grid" facts={evaluationFacts(proposal.status, evaluation)} />
        )}
        <ChecksList
          client={client}
          params={{ proposal_id: proposal.id }}
          emptyText={
            evaluation
              ? undefined
              : (checkState(proposal).detail ?? 'Its checks are written on the first check run.')
          }
          worse={evaluation?.worse_checks.map((check) => check.check_id)}
        />
      </>
    ),
  }
}

export function proposalSections(
  proposal: Proposal,
  ctx: {
    client: ImprovementApi
    current: Item | null
    isAdmin: boolean
    skillApply?: boolean
    settle?: DetailSection | null
  },
): DetailSection[] {
  if (proposal.content_hidden) return [hiddenSection()]
  if (ctx.settle) return [ctx.settle, evidenceSection(proposal, ctx.isAdmin)]
  if (isSettledConflict(proposal))
    return [settledConflictSection(proposal, ctx.current), evidenceSection(proposal, ctx.isAdmin)]
  if (proposal.skill)
    return [
      ...skillSections(proposal.skill),
      ctx.skillApply ? checksSection(proposal, ctx.client) : null,
    ].filter((s): s is DetailSection => s !== null)
  const sections: (DetailSection | null)[] = [
    statementSection(proposal, ctx.current),
    semanticSection(proposal),
    teachingSection(proposal),
    evidenceSection(proposal, ctx.isAdmin),
    checksSection(proposal, ctx.client),
  ]
  return sections.filter((s): s is DetailSection => s !== null)
}

function skillTarget(skill: SkillProposal): string {
  const target = skill.target
  if (target.kind === 'new') return 'A new skill'
  const where =
    target.source === 'store'
      ? 'in the Store'
      : `in the ${target.marketplace_id ?? ''} marketplace${target.path ? ` (${target.path})` : ''}`
  return `An update to ${target.name ?? 'an existing skill'} ${where}`
}

function skillApplied(skill: SkillProposal): DetailSection | null {
  const applied = skill.applied
  if (!applied) return null
  if (applied.destination === 'marketplace_manual')
    return {
      id: 'applied',
      title: 'Hand-off to the marketplace',
      body: (
        <>
          <Note tone="neutral">
            {currentBrand().full} cannot change a curated marketplace. Give the drafted skill above
            to its maintainers to apply.
          </Note>
          <FactList
            facts={[
              { label: 'Marketplace', value: applied.marketplace_id ?? '' },
              { label: 'File', value: applied.path ?? '' },
            ]}
          />
        </>
      ),
    }
  return {
    id: 'applied',
    title: 'Published to the Store',
    body: (
      <>
        {(applied.groups_failed?.length ?? 0) > 0 && (
          <Note tone="warn">
            It could not be installed for {applied.groups_failed?.join(', ')}. Add those groups to
            it on the Access page.
          </Note>
        )}
        {applied.store_review === 'blocked_llm' && (
          <Note tone="danger">
            The Store’s safety review blocked it, so nobody receives it. An admin can review the
            submission in the Store.
          </Note>
        )}
        <FactList
          facts={[
            { label: 'Store review', value: applied.store_review ?? 'Unknown' },
            {
              label: 'Installed for',
              value: applied.groups?.length ? applied.groups.join(', ') : 'Unchanged',
            },
            { label: 'Version', value: applied.version ?? '' },
          ]}
        />
      </>
    ),
  }
}

function skillSections(skill: SkillProposal): DetailSection[] {
  const applied = skillApplied(skill)
  return [
    ...(applied ? [applied] : []),
    {
      id: 'skill',
      title: 'Drafted skill',
      body: (
        <>
          <FactList
            facts={[
              { label: 'Name', value: skill.name },
              { label: 'When to use it', value: skill.description },
              { label: 'Proposes', value: skillTarget(skill) },
            ]}
          />
          <ProseBlock source={skill.body} />
        </>
      ),
    },
    {
      id: 'source',
      title: 'Why it was drafted',
      body: (
        <>
          {!skill.overlap_checked && (
            <Note tone="warn">
              The marketplace or the Store could not be listed when this was drafted, so an existing
              skill may already cover it.
            </Note>
          )}
          <FactList
            facts={[
              { label: 'Conversation Topic', value: skill.topic_name || 'Not named yet' },
              { label: 'Why a skill', value: skill.routing_reason },
            ]}
          />
        </>
      ),
      footer: <AppLink href={FINDINGS_PATH}>Open Topic Findings</AppLink>,
    },
  ]
}

function teachingSection(proposal: Proposal): DetailSection | null {
  const findings = proposal.topic_findings ?? []
  if (findings.length === 0) return null
  return {
    id: 'topic-findings',
    title: 'Repeated teaching',
    body: (
      <>
        <Note tone="neutral">
          People in these places keep teaching or correcting the assistant, more than elsewhere on
          this instance. Weigh the statement against what they taught.
        </Note>
        <FactList
          facts={findings.map((finding) => ({
            label: finding.node_name ?? 'Not named yet',
            value: teachingText(finding),
          }))}
        />
      </>
    ),
  }
}

function teachingText(finding: ProposalTopicFinding): string {
  const where = finding.level === 'category' ? 'Conversation Category' : 'Conversation Topic'
  const own = `${finding.conversations} of this proposal's ${pluralWord(finding.conversations, 'conversation')}`
  return `${where}; ${own} sit here.`
}

function evidenceSection(proposal: Proposal, isAdmin: boolean): DetailSection {
  const summary = proposal.evidence_summary
  if (proposal.evidence_withheld && summary) {
    const signals = Object.entries(summary.signal_kinds)
      .map(([kind, count]) => `${label(SIGNAL_LABELS, kind)} ${count}`)
      .join(', ')
    return {
      id: 'evidence',
      title: 'Evidence',
      meta: evidenceCountsText(proposal) || undefined,
      body: (
        <>
          <Note tone="neutral">
            The evidence quotes other people's conversations, so you see how many there were. Admins
            see the conversations.
          </Note>
          <FactList
            facts={[
              { label: 'Conversations', value: summary.conversations },
              { label: 'People', value: summary.people },
              { label: 'First', value: <Timestamp value={summary.first_at ?? null} /> },
              { label: 'Latest', value: <Timestamp value={summary.last_at ?? null} /> },
              { label: 'Signals', value: signals || '—' },
            ]}
          />
        </>
      ),
    }
  }
  return {
    id: 'evidence',
    title: 'Evidence',
    meta: evidenceCountsText(proposal) || undefined,
    body: (
      <EvidenceTable rows={proposal.evidence} empty="No evidence recorded." isAdmin={isAdmin} />
    ),
  }
}

function effectFacts(proposal: Proposal) {
  const effects = proposal.effects
  if (!effects) return []
  const retires =
    proposal.status === 'applied'
      ? effects.retires.filter((i) => i.retired_by_this)
      : effects.retires.filter((i) => i.active)
  const result = effects.result
  return [
    ...(retires.length > 0
      ? [
          {
            label: proposal.status === 'applied' ? 'Retired' : 'Retires',
            value: <RetiredItems items={retires} />,
          },
        ]
      : []),
    ...(result
      ? [
          {
            label: 'Result',
            value: (
              <AppLink href={itemPath(result.item_id)}>
                {result.revision ? `Item, revision ${result.revision}` : 'The retired item'}
              </AppLink>
            ),
          },
        ]
      : []),
  ]
}

function reachFacts(proposal: Proposal, domains: Domain[], showHint: boolean) {
  if (proposal.skill) return [{ label: 'Reaches', value: 'Not applied yet' }]
  return [
    {
      label: 'Reaches',
      value:
        showHint && reachNote(proposal) && !personReach(proposal) ? (
          <span className="tw:flex tw:flex-col tw:items-end tw:gap-1">
            <ReachCell shared={proposal.shared_with} domains={domains} />
            <AudienceHintNote proposal={proposal} />
          </span>
        ) : (
          <ProposalReachCell proposal={proposal} domains={domains} />
        ),
    },
    ...(autopilotOn()
      ? []
      : [
          {
            label: 'Domain',
            value: (
              <DomainCell
                domainIds={proposal.domain_ids}
                unsharedIds={proposal.shared_with.unshared_domains}
                domains={domains}
                emptyText="None (admins decide it)"
              />
            ),
          },
        ]),
  ]
}

function showsCheck(proposal: Proposal, skillApply: boolean): boolean {
  if (autopilotOn()) return false
  if (proposal.target_kind === 'memory') return !(proposal.effects && proposal.action === 'retire')
  return proposal.target_kind === 'skill' && skillApply
}

export function proposalAside(
  proposal: Proposal,
  domains: Domain[],
  { skillApply = false, showHint = false }: { skillApply?: boolean; showHint?: boolean } = {},
): DetailSection[] {
  const agnes = agnesDecision(proposal)
  return [
    {
      id: 'facts',
      title: 'Details',
      body: (
        <FactList
          facts={[
            ...reachFacts(proposal, domains, showHint),
            { label: 'Why', value: proposal.effects?.reason ?? whyText(proposal) },
            ...heldFacts(proposal),
            ...(agnes?.reason
              ? [{ label: `${currentBrand().full}'s reason`, value: agnes.reason }]
              : []),
            ...(showsCheck(proposal, skillApply)
              ? [{ label: 'Check', value: <CheckMark proposal={proposal} /> }]
              : []),
            { label: 'Created', value: <Timestamp value={proposal.created_at} /> },
            ...(proposal.decided_at
              ? [{ label: 'Decided', value: <Timestamp value={proposal.decided_at} /> }]
              : []),
            ...effectFacts(proposal),
            ...(proposal.topic
              ? [
                  {
                    label: 'Conversation Topic',
                    value: proposal.topic.topic_name ?? 'Not named yet',
                  },
                ]
              : []),
            ...(proposal.who_decides && isOpen(proposal)
              ? [
                  {
                    label: 'Who decides',
                    value: decidedByText(proposal.who_decides, domains),
                  },
                ]
              : []),
            ...(cosignText(proposal, domains)
              ? [{ label: 'Co-signed', value: cosignText(proposal, domains) }]
              : []),
            ...(proposal.decided_by
              ? [{ label: 'Decided by', value: proposal.decided_by_name ?? 'Unknown person' }]
              : []),
          ]}
        />
      ),
    },
  ]
}
