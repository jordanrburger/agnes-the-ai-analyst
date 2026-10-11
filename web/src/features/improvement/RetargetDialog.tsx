import { Button, Checkbox, FormGroup, Label, Textarea } from '@keboola/design'
import { useEffect, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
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
            disabled={busy || statement.trim() === ''}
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
      <FormGroup>
        <Label>Domains</Label>
        {domains.map((domain) => (
          <Checkbox
            key={domain.id}
            checked={domainIds.includes(domain.id)}
            disabled={busy}
            onCheckedChange={(on: boolean) =>
              setDomainIds((current) =>
                on === true ? [...current, domain.id] : current.filter((d) => d !== domain.id),
              )
            }
          >
            {domain.name}
          </Checkbox>
        ))}
      </FormGroup>
    </DialogShell>
  )
}
