import { Button, FormGroup, Label, Select } from '@keboola/design'
import { useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { plural } from './model'
import type { PackageOption } from './types'

export function AssignDialog({
  count,
  packages,
  initialPackage,
  busy,
  onSubmit,
  onCancel,
}: {
  count: number
  packages: readonly PackageOption[]
  initialPackage: string
  busy: boolean
  onSubmit: (packageId: string) => void
  onCancel: () => void
}) {
  const [pkg, setPkg] = useState(initialPackage || packages[0]?.id || '')
  return (
    <DialogShell
      open
      title="Add to a data package"
      body={
        packages.length === 0
          ? 'There is no data package yet. Create one first, then add tables to it.'
          : `The ${plural(count, 'table', 'tables')} will reach everyone the package is granted to.`
      }
      initialFocusId="tables-assign-package"
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          {packages.length === 0 ? (
            <Button onClick={() => window.location.assign('/admin/data-packages/new')}>
              New data package
            </Button>
          ) : (
            <Button onClick={() => onSubmit(pkg)} disabled={pkg === '' || busy}>
              {busy ? 'Adding…' : 'Add'}
            </Button>
          )}
        </>
      }
    >
      {packages.length > 0 ? (
        <FormGroup>
          <Label htmlFor="tables-assign-package">Data package</Label>
          <Select
            id="tables-assign-package"
            sizing="medium"
            items={packages.map((p) => ({ value: p.id, label: p.name }))}
            value={pkg}
            onValueChange={(value) => setPkg(String(value ?? ''))}
          />
        </FormGroup>
      ) : null}
    </DialogShell>
  )
}
