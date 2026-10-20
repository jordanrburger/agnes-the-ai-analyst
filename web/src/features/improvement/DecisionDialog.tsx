import { Button, FormGroup, Label, Select, TextInput, Textarea } from '@keboola/design'
import { useEffect, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { DecisionWarnings } from './DecisionWarnings'
import { DomainPicker } from './DomainPicker'
import { decisionWarnings } from './format'
import type { DecisionBody, Domain, ProposalSummary, ShareTarget } from './types'

const EVERYONE = 'all'
const GROUP_PREFIX = 'group:'

interface Draft {
  title: string
  statement: string
  scope: string
  domainIds: string[]
  newText: string
  note: string
}

function draftOf(proposal: ProposalSummary): Draft {
  return {
    title: proposal.title,
    statement: proposal.statement,
    scope: proposal.scope,
    domainIds: [...proposal.domain_ids],
    newText: proposal.semantic?.new_text ?? '',
    note: '',
  }
}

function scopeItems(targets: ShareTarget[], current: string) {
  const items = [{ value: EVERYONE, label: 'Everyone' }]
  for (const target of targets) {
    if (!target.is_everyone) items.push({ value: GROUP_PREFIX + target.id, label: target.name })
  }
  if (!items.some((item) => item.value === current))
    items.push({ value: current, label: current.startsWith(GROUP_PREFIX) ? 'Group' : current })
  return items
}

export function decisionBody(proposal: ProposalSummary, draft: Draft): DecisionBody {
  const note = draft.note.trim() || null
  if (proposal.target_kind === 'semantic_model') {
    return { decision: 'approve', new_text: draft.newText, note }
  }
  return {
    decision: 'approve',
    title: draft.title,
    statement: draft.statement,
    scope: draft.scope,
    domain_ids: draft.domainIds,
    note,
  }
}

export interface DecisionDialogProps {
  open: boolean
  proposal: ProposalSummary
  domains: Domain[]
  audiences: ShareTarget[]
  busy: boolean
  onCancel: () => void
  onApprove: (body: DecisionBody) => void
}

export function DecisionDialog({
  open,
  proposal,
  domains,
  audiences,
  busy,
  onCancel,
  onApprove,
}: DecisionDialogProps) {
  const [draft, setDraft] = useState<Draft>(() => draftOf(proposal))
  useEffect(() => {
    if (open) setDraft(draftOf(proposal))
  }, [open, proposal])
  const set = (patch: Partial<Draft>) => setDraft((current) => ({ ...current, ...patch }))
  const semantic = proposal.target_kind === 'semantic_model'
  const warnings = decisionWarnings(proposal)
  const blocked = semantic
    ? draft.newText.trim() === '' || draft.note.trim() === ''
    : draft.statement.trim() === ''

  return (
    <DialogShell
      open={open}
      title="Approve this proposal"
      initialFocusId={semantic ? 'imp-new-text' : 'imp-statement'}
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={() => onApprove(decisionBody(proposal, draft))}
            disabled={busy || blocked}
          >
            {busy ? 'Applying…' : warnings.length > 0 ? 'Approve anyway' : 'Approve and apply'}
          </Button>
        </>
      }
    >
      {warnings.length > 0 && <DecisionWarnings warnings={warnings} />}
      {semantic ? (
        <FormGroup>
          <Label htmlFor="imp-new-text">Text</Label>
          <Textarea
            id="imp-new-text"
            value={draft.newText}
            onValueChange={(newText) => set({ newText })}
            maxLength={4000}
            disabled={busy}
          />
        </FormGroup>
      ) : (
        <>
          <FormGroup>
            <Label htmlFor="imp-title">Title</Label>
            <TextInput
              id="imp-title"
              value={draft.title}
              maxLength={200}
              disabled={busy}
              onValueChange={(title) => set({ title })}
            />
          </FormGroup>
          <FormGroup>
            <Label htmlFor="imp-statement">Statement</Label>
            <Textarea
              id="imp-statement"
              value={draft.statement}
              onValueChange={(statement) => set({ statement })}
              maxLength={4000}
              disabled={busy}
            />
          </FormGroup>
          <FormGroup>
            <Label htmlFor="imp-scope">Scope</Label>
            <Select
              id="imp-scope"
              sizing="medium"
              items={scopeItems(audiences, draft.scope)}
              value={draft.scope}
              onValueChange={(value) => set({ scope: String(value) })}
            />
          </FormGroup>
          <DomainPicker
            id="imp-domains"
            domains={domains}
            selected={draft.domainIds}
            onChange={(domainIds) => set({ domainIds })}
            disabled={busy}
          />
        </>
      )}
      <FormGroup>
        <Label htmlFor="imp-note">{semantic ? 'How you verified it' : 'Note (optional)'}</Label>
        <Textarea
          id="imp-note"
          value={draft.note}
          onValueChange={(note) => set({ note })}
          maxLength={2000}
          disabled={busy}
        />
      </FormGroup>
    </DialogShell>
  )
}
