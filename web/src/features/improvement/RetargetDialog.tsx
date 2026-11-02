import { Button, FormGroup, Label, Textarea } from '@keboola/design'
import { useEffect, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { DomainPicker } from './DomainPicker'
import type { Domain, Proposal, RetargetBody } from './types'

export interface RetargetDialogProps {
  open: boolean
  proposal: Proposal
  domains: Domain[]
  busy: boolean
  onCancel: () => void
  onMove: (body: RetargetBody) => void
}

export function RetargetDialog({
  open,
  proposal,
  domains,
  busy,
  onCancel,
  onMove,
}: RetargetDialogProps) {
  const [statement, setStatement] = useState('')
  const [domainIds, setDomainIds] = useState<string[]>([])
  useEffect(() => {
    if (!open) return
    setStatement(proposal.semantic?.new_text ?? proposal.statement)
    setDomainIds([])
  }, [open, proposal])

  return (
    <DialogShell
      open={open}
      title="Move to memory"
      body="The semantic-layer proposal closes, and a memory proposal opens with the same evidence. Only admins can see and decide it."
      initialFocusId="imp-retarget-statement"
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={() => onMove({ to: 'memory', statement, domain_ids: domainIds })}
            disabled={busy}
            disabledReason={
              statement.trim() === ''
                ? 'Enter the statement.'
                : domainIds.length === 0
                  ? 'Pick at least one domain.'
                  : undefined
            }
          >
            {busy ? 'Moving…' : 'Move to memory'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="imp-retarget-statement">Statement</Label>
        <Textarea
          id="imp-retarget-statement"
          value={statement}
          onValueChange={setStatement}
          maxLength={4000}
          disabled={busy}
        />
      </FormGroup>
      <DomainPicker
        id="imp-retarget-domains"
        domains={domains}
        selected={domainIds}
        onChange={setDomainIds}
        disabled={busy}
      />
    </DialogShell>
  )
}
