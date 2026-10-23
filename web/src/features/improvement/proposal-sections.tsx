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
import { CheckMark } from './CheckMark'
import { ChecksList, evaluationFacts } from './checks'
import { DomainCell } from './DomainCell'
import { EvidenceTable } from './evidence'
import { canEditStatement } from './edit-statement'
import { nextStepNoteActions } from './next-step-action'
import {
  evidenceCountsText,
  label,
  proposalChange,
  SIGNAL_LABELS,
  STATUS_LABELS,
  statusColor,
  WAITING_STATUSES,
  whyText,
} from './format'
import { StatementBody } from './StatementBody'
import { FINDINGS_PATH, itemPath, SOURCE_GAPS_PATH } from './paths'
import { ReachCell } from './ReachCell'
import type { Domain, Item, Proposal, ProposalTopicFinding, SkillProposal } from './types'
import { decidedByText, viewerNextStep } from './who-decides'

const REEVALUABLE = ['unverified', 'verified']

export interface ProposalHandlers {
  isAdmin: boolean
  skillApply?: boolean
  approveLabel?: string
  approve: () => void
  reject: () => void
  requeue: () => void
  edit: () => void
  retarget: () => void
  promote: () => void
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

const SKILL_DECIDABLE = ['unverified', 'verified']

function primaryButton(proposal: Proposal, handlers: ProposalHandlers) {
  if (proposal.target_kind === 'skill')
    return handlers.skillApply &&
      proposal.can_decide &&
      SKILL_DECIDABLE.includes(proposal.status) ? (
      <Button onClick={handlers.approve}>Approve…</Button>
    ) : undefined
  if (proposal.target_kind !== 'source_gap')
    return proposal.can_decide ? (
      <Button onClick={handlers.approve}>{handlers.approveLabel ?? 'Approve'}</Button>
    ) : undefined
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

export function proposalHeader(
  proposal: Proposal,
  handlers: ProposalHandlers,
  domains: Domain[],
  reviewHref: string,
): DetailHeader {
  const open = isOpen(proposal)
  const semantic = proposal.target_kind === 'semantic_model'
  const gap = proposal.target_kind === 'source_gap'
  const step = gap
    ? null
    : viewerNextStep(proposal, domains, canOpenAccess({ is_admin: handlers.isAdmin }))
  const requeueIsRecommended = step?.action?.kind === 'requeue'
  const editIsRecommended = step?.secondaryAction?.kind === 'edit'
  const menu: OverflowMenuItem[] = []
  if (canEditStatement(proposal) && !editIsRecommended)
    menu.push({ label: 'Edit statement', onSelect: handlers.edit })
  if (!semantic && !gap && REEVALUABLE.includes(proposal.status) && !requeueIsRecommended)
    menu.push({ label: 'Re-run checks', onSelect: handlers.requeue })
  if (semantic && open && handlers.isAdmin)
    menu.push({ label: 'Move to memory', onSelect: handlers.retarget })
  return {
    eyebrow: gap ? 'Source gap' : 'Improvement proposal',
    title: proposal.semantic?.address || proposal.title,
    subtitle: proposalChange(proposal, true),
    back: proposalBack(proposal, handlers.isAdmin, reviewHref),
    status: { label: label(STATUS_LABELS, proposal.status), color: statusColor(proposal.status) },
    facts: [
      ...(proposal.target_kind === 'memory' ||
      (proposal.target_kind === 'skill' && handlers.skillApply)
        ? [{ label: 'Check', value: <CheckMark proposal={proposal} /> }]
        : []),
      { label: 'Why', value: whyText(proposal) },
      { label: 'Created', value: <Timestamp value={proposal.created_at} /> },
      ...(proposal.decided_at
        ? [{ label: 'Decided', value: <Timestamp value={proposal.decided_at} /> }]
        : []),
    ],
    primaryAction: open ? primaryButton(proposal, handlers) : undefined,
    secondaryAction: open && proposal.can_decide ? rejectButton(proposal, handlers) : undefined,
    menu: menu.length ? menu : undefined,
  }
}

export function proposalNotes(proposal: Proposal, domains: Domain[], handlers: ProposalHandlers) {
  const step =
    proposal.target_kind === 'source_gap'
      ? null
      : viewerNextStep(proposal, domains, canOpenAccess({ is_admin: handlers.isAdmin }))
  const actions = step
    ? nextStepNoteActions(step, {
        isAdmin: handlers.isAdmin,
        canDecide: proposal.can_decide,
        canEdit: canEditStatement(proposal),
        approve: handlers.approve,
        reject: handlers.reject,
        edit: handlers.edit,
        requeue: handlers.requeue,
      })
    : []
  return (
    <>
      {step && (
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
      {proposal.retargeted_from && (
        <Note tone="neutral">
          Moved over from the semantic layer. Only admins see this proposal, because its evidence
          may quote conversations about data a domain's curators cannot read.
        </Note>
      )}
      {proposal.promoted_from_source_gap && (
        <Note tone="neutral">
          Promoted from Source gaps. Only admins see this proposal, because its evidence may quote
          conversations about data a domain's curators cannot read.
        </Note>
      )}
      {proposal.decision_note && (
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

function statementSection(proposal: Proposal, current: Item | null): DetailSection {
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

function semanticSection(proposal: Proposal): DetailSection | null {
  const edit = proposal.semantic
  if (!edit) return null
  return {
    id: 'semantic',
    title: 'Semantic layer edit',
    body: (
      <FactList
        facts={[
          { label: 'Address', value: edit.address },
          { label: 'Operation', value: edit.op },
          { label: 'Source text', value: edit.base_text || '–' },
          { label: 'Readers see now', value: edit.current_text || '–' },
          { label: 'Proposed text', value: edit.new_text },
          {
            label: 'Data probe',
            value: [edit.probe_verdict, edit.probe_reason].filter(Boolean).join(': '),
          },
        ]}
      />
    ),
  }
}

function checksSection(proposal: Proposal, client: ImprovementApi): DetailSection | null {
  if (proposal.target_kind !== 'memory' && proposal.target_kind !== 'skill') return null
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
  ctx: { client: ImprovementApi; current: Item | null; isAdmin: boolean; skillApply?: boolean },
): DetailSection[] {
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
            Agnes cannot change a curated marketplace. Give the drafted skill above to its
            maintainers to apply.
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
  const own = `${finding.conversations} of this proposal's conversation${finding.conversations === 1 ? '' : 's'}`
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

export function proposalAside(proposal: Proposal, domains: Domain[]): DetailSection[] {
  return [
    {
      id: 'facts',
      title: 'Details',
      body: (
        <FactList
          facts={[
            ...(proposal.skill
              ? [{ label: 'Reaches', value: 'Not applied yet' }]
              : [
                  {
                    label: 'Reaches',
                    value: <ReachCell shared={proposal.shared_with} domains={domains} />,
                  },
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
            ...(proposal.topic
              ? [
                  {
                    label: 'Conversation Topic',
                    value: proposal.topic.topic_name ?? 'Not named yet',
                  },
                ]
              : []),
            ...(proposal.who_decides
              ? [
                  {
                    label: 'Decided by',
                    value: decidedByText(proposal.who_decides, domains),
                  },
                ]
              : []),
            ...(proposal.decided_by
              ? [
                  {
                    label: 'Decided by',
                    value: proposal.decided_by_name ?? 'Unknown person',
                  },
                ]
              : []),
          ]}
        />
      ),
    },
  ]
}
