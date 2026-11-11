import { Button, FormGroup, Label, Select } from '@keboola/design'
import { useEffect, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import type { Domain, SourceGap } from './types'

const NO_DOMAIN = ''

export function GapDomainDialog({
  gap,
  domains,
  busy,
  onCancel,
  onSave,
}: {
  gap: SourceGap | null
  domains: Domain[]
  busy: boolean
  onCancel: () => void
  onSave: (domainId: string | null) => void
}) {
  const [domainId, setDomainId] = useState(NO_DOMAIN)
  useEffect(() => {
    if (gap) setDomainId(gap.domain?.domain_id ?? NO_DOMAIN)
  }, [gap])
  return (
    <DialogShell
      open={gap !== null}
      title="Set the gap's domain"
      body="The domain's curators see the gap and the questions it answers."
      initialFocusId="imp-gap-domain"
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button onClick={() => onSave(domainId === NO_DOMAIN ? null : domainId)} disabled={busy}>
            {busy ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="imp-gap-domain">Domain</Label>
        <Select
          id="imp-gap-domain"
          items={[
            { value: NO_DOMAIN, label: 'None' },
            ...domains.map((domain) => ({ value: domain.id, label: domain.name })),
          ]}
          value={domainId}
          onValueChange={(next) => setDomainId(next ?? NO_DOMAIN)}
          disabled={busy}
        />
      </FormGroup>
    </DialogShell>
  )
}
