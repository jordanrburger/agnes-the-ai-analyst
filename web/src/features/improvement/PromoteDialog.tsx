import { Button, FormGroup, Label, RadioGroup, Textarea, TextInput } from '@keboola/design'
import { useEffect, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { DomainPicker } from './DomainPicker'
import type { Domain, PromoteBody, ProposalSummary } from './types'

type Target = 'memory' | 'semantic_model'
type Op = 'append_caveat' | 'replace_text'

export interface PromoteDialogProps {
  open: boolean
  proposal: Pick<ProposalSummary, 'statement' | 'domain_ids'>
  domains: Domain[]
  busy: boolean
  onCancel: () => void
  onPromote: (body: PromoteBody) => void
}

export function PromoteDialog({
  open,
  proposal,
  domains,
  busy,
  onCancel,
  onPromote,
}: PromoteDialogProps) {
  const [target, setTarget] = useState<Target>('memory')
  const [statement, setStatement] = useState('')
  const [domainIds, setDomainIds] = useState<string[]>([])
  const [address, setAddress] = useState('')
  const [op, setOp] = useState<Op>('append_caveat')
  const [newText, setNewText] = useState('')
  useEffect(() => {
    if (!open) return
    setTarget('memory')
    setStatement(proposal.statement)
    setDomainIds(proposal.domain_ids)
    setAddress('')
    setOp('append_caveat')
    setNewText(proposal.statement)
  }, [open, proposal])

  const toMemory = target === 'memory'
  const ready = toMemory
    ? statement.trim() !== ''
    : address.trim().length >= 3 && newText.trim() !== ''
  const submit = () =>
    onPromote(
      toMemory
        ? { to: 'memory', statement, domain_ids: domainIds }
        : { to: 'semantic_model', address: address.trim(), op, new_text: newText },
    )

  return (
    <DialogShell
      open={open}
      title="Promote this source gap"
      body={
        toMemory
          ? 'It becomes a memory proposal in Review, with its evidence, and its checks run. Only admins see and decide it.'
          : 'A semantic-layer proposal opens at the address with the gap’s evidence, and the gap closes.'
      }
      initialFocusId="imp-promote-target"
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={submit}
            disabled={busy}
            disabledReason={ready ? undefined : 'Fill in the text to promote.'}
          >
            {busy ? 'Promoting…' : 'Promote'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label id="imp-promote-target">Promote to</Label>
        <RadioGroup<Target>
          variant="radio-block"
          aria-labelledby="imp-promote-target"
          value={target}
          onValueChange={setTarget}
        >
          <RadioGroup.Item
            value="memory"
            description="A rule a later answer must follow, for reviewers to approve."
          >
            Memory
          </RadioGroup.Item>
          <RadioGroup.Item
            value="semantic_model"
            description="A correction to a model that covers the dataset."
          >
            Semantic layer
          </RadioGroup.Item>
        </RadioGroup>
      </FormGroup>
      {toMemory ? (
        <>
          <FormGroup>
            <Label htmlFor="imp-promote-statement">Statement</Label>
            <Textarea
              id="imp-promote-statement"
              value={statement}
              onValueChange={setStatement}
              maxLength={4000}
              disabled={busy}
            />
          </FormGroup>
          <DomainPicker
            id="imp-promote-domains"
            domains={domains}
            selected={domainIds}
            onChange={setDomainIds}
            disabled={busy}
          />
        </>
      ) : (
        <>
          <FormGroup>
            <Label htmlFor="imp-promote-address">Address</Label>
            <TextInput
              id="imp-promote-address"
              value={address}
              maxLength={1000}
              placeholder="model#dataset:orders/ai_context"
              disabled={busy}
              onValueChange={setAddress}
            />
          </FormGroup>
          <FormGroup>
            <Label id="imp-promote-op">Change</Label>
            <RadioGroup<Op>
              variant="radio-block"
              aria-labelledby="imp-promote-op"
              value={op}
              onValueChange={setOp}
            >
              <RadioGroup.Item value="append_caveat">Add a caveat</RadioGroup.Item>
              <RadioGroup.Item value="replace_text">Replace the text</RadioGroup.Item>
            </RadioGroup>
          </FormGroup>
          <FormGroup>
            <Label htmlFor="imp-promote-text">Text</Label>
            <Textarea
              id="imp-promote-text"
              value={newText}
              onValueChange={setNewText}
              maxLength={4000}
              disabled={busy}
            />
          </FormGroup>
        </>
      )}
    </DialogShell>
  )
}
