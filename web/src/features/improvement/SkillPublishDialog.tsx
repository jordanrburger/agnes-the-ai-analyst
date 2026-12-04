import { Button, FormGroup, Label, MultiCombobox } from '@keboola/design'
import { useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { NoteField } from './NoteField'
import type { DecisionBody, ShareTarget, SkillProposal } from './types'
import { currentBrand } from '../../brand'

export interface SkillPublishDialogProps {
  skill: SkillProposal
  audiences: ShareTarget[]
  busy: boolean
  onCancel: () => void
  onApprove: (body: DecisionBody) => void
}

function copy(skill: SkillProposal) {
  const target = skill.target
  if (target.kind === 'new')
    return {
      title: 'Publish this skill',
      body: 'It is published to the Store as an organisation skill. Once the Store’s safety review passes, anyone can find it there, and it is installed for every member of the groups you choose.',
      confirm: 'Publish',
    }
  if (target.source === 'store')
    return {
      title: 'Update this Store skill',
      body: `${target.name ?? 'The skill'} gets a new version. People keep the current version until the Store’s safety review approves the new one.`,
      confirm: 'Submit the update',
    }
  return {
    title: 'Approve this update',
    body: `${target.name ?? 'The skill'} lives in the ${target.marketplace_id ?? ''} marketplace, which ${currentBrand().full} cannot change. Approving records the decision and shows the finished skill and its path for the marketplace’s maintainers to apply.`,
    confirm: 'Approve',
  }
}

export function SkillPublishDialog({
  skill,
  audiences,
  busy,
  onCancel,
  onApprove,
}: SkillPublishDialogProps) {
  const [groups, setGroups] = useState<ShareTarget[]>([])
  const [note, setNote] = useState('')
  const isNew = skill.target.kind === 'new'
  const text = copy(skill)
  const approve = () =>
    onApprove({
      decision: 'approve',
      note: note.trim() || null,
      ...(isNew ? { groups: groups.map((group) => group.id) } : {}),
    })
  return (
    <DialogShell
      open
      title={text.title}
      body={text.body}
      initialFocusId={isNew ? 'imp-skill-groups' : 'imp-skill-note'}
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={approve}
            disabled={busy}
            disabledReason={isNew && groups.length === 0 ? 'Pick at least one group.' : undefined}
          >
            {busy ? 'Publishing…' : text.confirm}
          </Button>
        </>
      }
    >
      {isNew && (
        <FormGroup>
          <Label htmlFor="imp-skill-groups">Install for</Label>
          <MultiCombobox<ShareTarget>
            id="imp-skill-groups"
            placeholder="Add a group"
            items={audiences}
            value={groups}
            disabled={busy}
            itemToStringLabel={(group) => group.name}
            isItemEqualToValue={(a, b) => a.id === b.id}
            onValueChange={setGroups}
          />
        </FormGroup>
      )}
      <NoteField
        id="imp-skill-note"
        label="Note (optional)"
        value={note}
        onChange={setNote}
        disabled={busy}
      />
    </DialogShell>
  )
}
