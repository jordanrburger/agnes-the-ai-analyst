import { Button, FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useState } from 'react'
import { AppLink } from '../../patterns/AppLink'
import { DialogShell } from '../../patterns/DialogShell'
import { StateView } from '../../patterns/StateView'

import { packageSlug } from './packageModel'
import type { PackageOption } from './types'
import { pluralize } from '../../patterns/pluralize'

export function AssignDialog({
  count,
  packages,
  initialPackage,
  loading,
  error,
  busy,
  onSubmit,
  onCreate,
  onCancel,
}: {
  count: number
  packages: readonly PackageOption[]
  initialPackage: string
  loading: boolean
  error: Error | null
  busy: boolean
  onSubmit: (packageId: string) => void
  onCreate?: (name: string) => void
  onCancel: () => void
}) {
  const [picked, setPicked] = useState(initialPackage)
  const pkg = picked || packages[0]?.id || ''
  const [newName, setNewName] = useState('')
  const ready = !loading && !error
  const typed = newName.trim()
  const creating = typed !== ''
  const badName = creating && packageSlug(typed) === ''
  return (
    <DialogShell
      open
      title="Add to a data package"
      body={
        error
          ? `Could not load the data packages: ${error.message} Close this and try again.`
          : loading
            ? `Pick the package the ${pluralize(count, 'table', 'tables')} should join.`
            : packages.length === 0
              ? onCreate
                ? 'There is no data package yet. Type a name below to create one.'
                : 'There is no data package yet. Create one first, then add tables to it.'
              : `The ${pluralize(count, 'table', 'tables')} will reach everyone the package is granted to.`
      }
      initialFocusId="tables-assign-package"
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          {ready && packages.length === 0 && !onCreate ? (
            <Button onClick={() => window.location.assign('/admin/data-packages/new')}>
              New data package
            </Button>
          ) : creating && onCreate ? (
            <Button
              onClick={() => onCreate(typed)}
              disabled={busy}
              disabledReason={
                !ready
                  ? 'Waiting for the package list.'
                  : badName
                    ? 'Enter a name with at least one letter or digit.'
                    : undefined
              }
            >
              {busy ? 'Creating…' : 'Create and add'}
            </Button>
          ) : (
            <Button
              onClick={() => onSubmit(pkg)}
              disabled={busy}
              disabledReason={
                !ready
                  ? 'Waiting for the package list.'
                  : pkg === ''
                    ? 'Pick a package.'
                    : undefined
              }
            >
              {busy ? 'Adding…' : 'Add'}
            </Button>
          )}
        </>
      }
    >
      {loading ? (
        <StateView state="loading" message="Loading data packages" />
      ) : ready ? (
        <>
          {packages.length > 0 && (
            <FormGroup>
              <Label htmlFor="tables-assign-package">Data package</Label>
              <Select
                id="tables-assign-package"
                items={packages.map((p) => ({ value: p.id, label: p.name }))}
                value={pkg}
                disabled={creating && !!onCreate}
                onValueChange={(value) => setPicked(String(value ?? ''))}
              />
            </FormGroup>
          )}
          {onCreate && (
            <FormGroup>
              <Label htmlFor="tables-assign-new-package">Or create a new package</Label>
              <TextInput
                id="tables-assign-new-package"
                value={newName}
                placeholder="Package name"
                disabled={busy}
                onChange={(event) => setNewName(event.target.value)}
              />
              {badName && (
                <FormGroup.Error role="alert">
                  That name has no letters or digits to make a URL slug from — give it some.
                </FormGroup.Error>
              )}
            </FormGroup>
          )}
          <AppLink href="/admin/data-packages/new">Open the full builder</AppLink>
        </>
      ) : null}
    </DialogShell>
  )
}
