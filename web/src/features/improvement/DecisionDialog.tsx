import {
  Button,
  ButtonInline,
  FormGroup,
  Label,
  Select,
  Textarea,
  ToggleGroup,
} from '@keboola/design'
import { useState } from 'react'
import { FactList, Note } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import type { ImprovementApi } from './api'
import { DecisionWarnings } from './DecisionWarnings'
import { DomainPicker } from './DomainPicker'
import { personReach } from './ReachCell'
import { draftOfStatement, statementEditChanged, type StatementDraft } from './edit-statement'
import { retiresText, showsEffects, skipsChecks } from './effects'
import { decisionWarnings } from './format'
import { autopilotOn } from './autopilot'
import { StatementChangedNote } from './StatementChangedNote'
import type { DecisionBody, Domain, ProposalSummary, ShareTarget } from './types'
import { useReachPreview } from './useReachPreview'

const EVERYONE = 'all'
const GROUP_PREFIX = 'group:'

interface ScopeItem {
  value: string
  label: string
}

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
    scope: proposal.suggested_scope?.scope ?? proposal.scope,
    domainIds: [...proposal.domain_ids],
    newText: proposal.semantic?.new_text ?? '',
    note: '',
  }
}

function everyoneLabel(domainIds: readonly string[]): string {
  return domainIds.length > 0 && !autopilotOn() ? 'Everyone who receives its domains' : 'Everyone'
}

function personItem(proposal: ProposalSummary): ScopeItem | null {
  const label = personReach(proposal)
  return label && proposal.suggested_scope ? { value: proposal.suggested_scope.scope, label } : null
}

function scopeItems(
  targets: ShareTarget[],
  current: string,
  everyone = 'Everyone',
  person: ScopeItem | null = null,
) {
  const items: ScopeItem[] = [...(person ? [person] : []), { value: EVERYONE, label: everyone }]
  for (const target of targets) {
    if (!target.is_everyone) items.push({ value: GROUP_PREFIX + target.id, label: target.name })
  }
  if (!items.some((item) => item.value === current))
    items.push({ value: current, label: current.startsWith(GROUP_PREFIX) ? 'Group' : current })
  return items
}

function scopeLabel(
  targets: ShareTarget[],
  scope: string,
  everyone = 'Everyone',
  person: ScopeItem | null = null,
): string {
  return (
    scopeItems(targets, scope, everyone, person).find((item) => item.value === scope)?.label ??
    scope
  )
}

export function widening(proposal: ProposalSummary, scope: string): boolean {
  const current = proposal.target_scope
  return current != null && current !== EVERYONE && current !== scope
}

export function decisionBody(
  proposal: ProposalSummary,
  draft: Draft,
  seen: StatementDraft,
  asNewItem = false,
): DecisionBody {
  const note = draft.note.trim() || null
  if (proposal.target_kind === 'semantic_model') {
    return { decision: 'approve', new_text: draft.newText, note }
  }
  const atPerson = personItem(proposal)?.value === draft.scope
  return {
    decision: 'approve',
    title: draft.title,
    statement: draft.statement,
    scope: draft.scope,
    domain_ids: atPerson ? [] : draft.domainIds,
    note,
    expected_statement: seen.statement,
    expected_title: seen.title,
    ...(asNewItem ? { as_new_item: true } : {}),
  }
}

export interface DecisionDialogProps {
  open: boolean
  proposal: ProposalSummary
  domains: Domain[]
  audiences: ShareTarget[]
  busy: boolean
  asNewItem?: boolean
  reach?: ImprovementApi['reach']
  onCancel: () => void
  onApprove: (body: DecisionBody) => void
  title?: string
  lead?: string
}

function approveLabel(busy: boolean, asNewItem: boolean, unchecked: boolean, warned: boolean) {
  if (busy) return 'Applying…'
  if (asNewItem) return 'Add as a new item'
  if (unchecked) return 'Approve without checks'
  return warned ? 'Approve anyway' : 'Approve and apply'
}

export function DecisionDialog({
  open,
  proposal,
  domains,
  audiences,
  busy,
  asNewItem = false,
  reach,
  onCancel,
  onApprove,
  title = 'Approve this proposal',
  lead,
}: DecisionDialogProps) {
  const [draft, setDraft] = useState<Draft>(() => draftOf(proposal))
  const [seen, setSeen] = useState<StatementDraft>(() => draftOfStatement(proposal))
  const [changingReach, setChangingReach] = useState(false)
  const set = (patch: Partial<Draft>) => setDraft((current) => ({ ...current, ...patch }))
  const semantic = proposal.target_kind === 'semantic_model'
  const latest = draftOfStatement(proposal)
  const changedMeanwhile = !semantic && statementEditChanged(latest, seen)
  const warnings = decisionWarnings(proposal)
  const blocked =
    changedMeanwhile ||
    (semantic
      ? draft.newText.trim() === '' || draft.note.trim() === ''
      : draft.statement.trim() === '')
  const effects = showsEffects(proposal) && !semantic
  const unchecked = !semantic && skipsChecks(proposal, draft.statement)
  const retires = effects ? retiresText(proposal) : null
  const person = personItem(proposal)
  const atPerson = person !== null && draft.scope === person.value
  const preview = useReachPreview(
    effects && !atPerson ? reach : undefined,
    draft.scope,
    draft.domainIds,
    { domains, audiences },
  )
  const effectNotes = [
    ...(preview?.warning ? [{ id: 'reach', tone: 'warn' as const, title: preview.warning }] : []),
    ...(unchecked
      ? [
          {
            id: 'unchecked',
            tone: 'warn' as const,
            title: 'Edited text skips the checks: the item will be Not verified.',
          },
        ]
      : []),
  ]
  const useLatest = () => {
    set(latest)
    setSeen(latest)
  }

  return (
    <DialogShell
      open={open}
      title={title}
      body={lead ? <span>{lead}</span> : undefined}
      initialFocusId={semantic ? 'imp-new-text' : 'imp-note'}
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={() => onApprove(decisionBody(proposal, draft, seen, asNewItem))}
            disabled={busy}
            disabledReason={
              changedMeanwhile
                ? 'Someone changed this statement meanwhile. Reopen it to see the latest.'
                : blocked
                  ? 'Fill in the text first.'
                  : undefined
            }
          >
            {approveLabel(busy, asNewItem, unchecked, warnings.length > 0)}
          </Button>
        </>
      }
    >
      {changedMeanwhile && (
        <StatementChangedNote
          latest={latest}
          mine={draft}
          onUseLatest={useLatest}
          onKeepMine={() => setSeen(latest)}
        />
      )}
      {warnings.length > 0 && <DecisionWarnings warnings={warnings} />}
      {effectNotes.length > 0 && <Note items={effectNotes} />}
      {!semantic && (preview || retires || !changingReach) && (
        <FactList
          facts={[
            ...(preview || !changingReach
              ? [
                  {
                    label: 'Reaches',
                    value:
                      preview?.text ??
                      scopeLabel(audiences, draft.scope, everyoneLabel(draft.domainIds), person),
                  },
                ]
              : []),
            ...(retires ? [{ label: 'Retires', value: retires }] : []),
          ]}
        />
      )}
      {!semantic && proposal.target_scope && widening(proposal, draft.scope) && (
        <Note
          items={[
            {
              id: 'widens',
              tone: 'warn',
              title: `Widens: ${scopeLabel(audiences, proposal.target_scope)} → ${scopeLabel(audiences, draft.scope)}`,
              detail: 'Approving it as proposed needs an admin.',
              action: {
                label: `Keep it in ${scopeLabel(audiences, proposal.target_scope)}`,
                onClick: () => set({ scope: proposal.target_scope ?? draft.scope }),
              },
            },
          ]}
        />
      )}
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
          {(proposal.team_hint_choices ?? []).length > 0 && (
            <FormGroup>
              <Label id="imp-scope-choice">Reaches</Label>
              <ToggleGroup
                type="single"
                aria-labelledby="imp-scope-choice"
                aria-describedby="imp-scope-choice-help"
                value={draft.scope}
                disabled={busy}
                onValueChange={(value: string) => value && set({ scope: value })}
              >
                <ToggleGroup.Item value={EVERYONE}>
                  {everyoneLabel(draft.domainIds)}
                </ToggleGroup.Item>
                {(proposal.team_hint_choices ?? []).map((choice) => (
                  <ToggleGroup.Item key={choice.id} value={GROUP_PREFIX + choice.id}>
                    {choice.name}
                  </ToggleGroup.Item>
                ))}
              </ToggleGroup>
              <FormGroup.Help id="imp-scope-choice-help">
                Taught as one team's knowledge, and the author is in each of these groups.
              </FormGroup.Help>
            </FormGroup>
          )}
          {changingReach ? (
            <>
              <FormGroup>
                <Label htmlFor="imp-scope">Reaches</Label>
                <Select
                  id="imp-scope"
                  items={scopeItems(audiences, draft.scope, everyoneLabel(draft.domainIds), person)}
                  value={draft.scope}
                  onValueChange={(value) => set({ scope: String(value) })}
                />
              </FormGroup>
              {atPerson ? (
                <FormGroup.Help>
                  Domains are not available for one person's knowledge. Choose a wider reach to add
                  them.
                </FormGroup.Help>
              ) : (
                <DomainPicker
                  id="imp-domains"
                  domains={domains}
                  selected={draft.domainIds}
                  onChange={(domainIds) => set({ domainIds })}
                  disabled={busy}
                />
              )}
            </>
          ) : (
            <ButtonInline onClick={() => setChangingReach(true)} disabled={busy}>
              Change who it reaches
            </ButtonInline>
          )}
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
