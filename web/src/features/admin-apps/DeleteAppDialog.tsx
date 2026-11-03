import { Button, Checkbox } from '@keboola/design'
import { useState } from 'react'
import { DialogShell } from '../../patterns'
import type { AdminAppRow } from './api'
import { pluralize } from '../../patterns/pluralize'

export function DeleteAppDialog({
  app,
  busy,
  onClose,
  onConfirm,
}: {
  app: AdminAppRow
  busy: boolean
  onClose: () => void
  onConfirm: (deleteTables: boolean) => void
}) {
  const [deleteTables, setDeleteTables] = useState(false)
  return (
    <DialogShell
      open
      title="Delete app?"
      body={`${app.name} (${app.slug}) owned by ${app.owner_email} is stopped, its service token revoked, and the code and git history Agnes hosts for it and its registry entry deleted. This cannot be undone.`}
      onDismiss={onClose}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="danger"
            disabled={busy}
            onClick={() => onConfirm(deleteTables)}
          >
            {busy ? 'Deleting…' : 'Delete app'}
          </Button>
        </>
      }
    >
      {app.tables > 0 && (
        <Checkbox checked={deleteTables} onCheckedChange={(on) => setDeleteTables(on === true)}>
          Also delete the {pluralize(app.tables, 'table')} this app collected. Left unchecked, they
          stay in the catalog.
        </Checkbox>
      )}
    </DialogShell>
  )
}
