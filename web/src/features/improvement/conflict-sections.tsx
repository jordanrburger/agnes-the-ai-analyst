import { AppLink, FactList, Note, Timestamp, type DetailSection } from '../../patterns'
import type { FormSection, FormSections, FormValues } from '../../patterns/FormPage'
import { conflictOptions, type ConflictSides } from '../decisions/ConflictChoice'
import { requestPath, type DecisionRequest } from '../decisions/requests'
import { WAITING_STATUSES } from './format'
import { itemPath } from './paths'
import { StatementBody } from './StatementBody'
import type { Item, Proposal } from './types'

export type ConflictChoiceValue = 'current' | 'new'

export interface ConflictState {
  sides: ConflictSides
  canSettle: boolean
  viaRequest: boolean
}

type Settle = (choice: ConflictChoiceValue, why: string | null) => Promise<unknown>

export function isConflictProposal(proposal: Proposal): boolean {
  return proposal.action === 'resolve_conflict' || proposal.conflict_request != null
}

export function openConflictRequestId(proposal: Proposal): string | null {
  const request = proposal.conflict_request
  return request && request.status === 'open' ? request.id : null
}

function fallbackSides(proposal: Proposal, current: Item): ConflictSides {
  return {
    subject: current.title,
    question: `Which is right about “${current.title}”?`,
    current: {
      choice: 'current',
      label: 'In the Brain now',
      statement: current.statement,
      said_by: [],
      said_at: current.updated_at,
      item_id: current.id,
    },
    new: {
      choice: 'new',
      label: 'New statement',
      statement: proposal.statement,
      said_by: [],
      said_at: proposal.created_at,
    },
  }
}

export function conflictState(
  proposal: Proposal,
  current: Item | null,
  request: DecisionRequest | null,
  requestFailed = false,
): ConflictState | null {
  if (!isConflictProposal(proposal) || !WAITING_STATUSES.includes(proposal.status)) return null
  const sides = request?.origin === 'memory_conflict' ? (request.conflict ?? null) : null
  if (sides && request) return { sides, canSettle: request.can_decide, viaRequest: true }
  const viaRequest = openConflictRequestId(proposal) !== null
  if ((viaRequest && !requestFailed) || current?.status !== 'active') return null
  return {
    sides: fallbackSides(proposal, current),
    canSettle: proposal.can_decide && !viaRequest,
    viaRequest,
  }
}

export function ConflictNotes({
  state,
  requestFailed,
  onRetry,
}: {
  state: ConflictState
  requestFailed: boolean
  onRetry: () => void
}) {
  if (requestFailed)
    return (
      <Note
        tone="warn"
        heading="Couldn't load the decision request"
        actions={[{ label: 'Try again', onClick: onRetry }]}
      >
        This contradiction is settled through its decision request. Try again to settle it here.
      </Note>
    )
  if (state.canSettle) return null
  return (
    <Note tone="neutral">
      An admin, or someone who decides for this knowledge, settles it. You can read both versions
      here.
    </Note>
  )
}

export function isSettledConflict(proposal: Proposal): boolean {
  return (
    isConflictProposal(proposal) &&
    (proposal.status === 'applied' || proposal.status === 'rejected')
  )
}

function settledBy(proposal: Proposal): string {
  return proposal.decided_by_name ?? 'someone'
}

export function SettledConflictNote({ proposal }: { proposal: Proposal }) {
  const request = proposal.conflict_request
  const applied = proposal.status === 'applied'
  return (
    <Note
      tone="neutral"
      heading={`Settled by ${settledBy(proposal)}`}
      actions={
        request
          ? [{ label: 'Open the decision request', href: requestPath(request.id) }]
          : undefined
      }
    >
      {applied
        ? 'They picked the new statement. The Brain now says it, and every agent uses it.'
        : 'They kept what the Brain said. The new statement was not added.'}
      {proposal.decided_at && (
        <>
          {' '}
          Settled <Timestamp value={proposal.decided_at} />.
        </>
      )}
    </Note>
  )
}

function liveItem(proposal: Proposal, current: Item | null): Item | null {
  if (!current || current.status !== 'active') return null
  const resultId = proposal.effects?.result?.item_id
  return proposal.status === 'applied' && resultId && resultId !== current.id ? null : current
}

export function settledConflictSection(proposal: Proposal, current: Item | null): DetailSection {
  const applied = proposal.status === 'applied'
  const live = liveItem(proposal, current)
  const picked = applied && live?.statement !== proposal.statement
  return {
    id: 'statement',
    title: 'Statement',
    body: (
      <FactList
        layout="columns"
        facts={[
          ...(picked
            ? [{ label: 'Picked', value: <StatementBody statement={proposal.statement} /> }]
            : []),
          ...(live
            ? [{ label: 'In the Brain now', value: <StatementBody statement={live.statement} /> }]
            : []),
          ...(applied
            ? []
            : [{ label: 'Not kept', value: <StatementBody statement={proposal.statement} /> }]),
        ]}
      />
    ),
    footer: live ? <AppLink href={itemPath(live.id)}>Open the item</AppLink> : undefined,
  }
}

function settleForm(state: ConflictState, onSettle: Settle): FormSection {
  return {
    id: 'settle',
    title: 'Settle it',
    fields: [
      {
        kind: 'choice',
        name: 'memory_conflict_choice',
        label: 'Which statement is right',
        required: true,
        requiredMessage: 'Pick one of the two statements.',
        layout: 'columns',
        disabled: !state.canSettle,
        options: conflictOptions(state.sides),
      },
      {
        kind: 'multiline',
        name: 'rationale',
        label: 'Why (optional)',
        maxLength: state.viaRequest ? 4000 : 2000,
      },
    ],
    values: { memory_conflict_choice: '', rationale: '' },
    submitLabel: 'Confirm',
    submitDisabled: !state.canSettle,
    onSubmit: (values: FormValues) =>
      onSettle(
        values.memory_conflict_choice === 'new' ? 'new' : 'current',
        String(values.rationale ?? '').trim() || null,
      ),
  }
}

export function settleSection(
  proposal: Proposal,
  state: ConflictState,
  forms: FormSections,
  onSettle: Settle,
): DetailSection {
  return {
    id: 'settle',
    title: 'Settle it',
    description: 'The one you pick is what every agent uses from then on.',
    body: forms.body(settleForm(state, onSettle), proposal.id),
  }
}
