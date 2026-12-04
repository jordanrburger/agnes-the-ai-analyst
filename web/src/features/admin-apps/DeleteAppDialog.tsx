import { Checkbox } from '@keboola/design'
import { useState } from 'react'
import { ConfirmAction } from '../../patterns'
import type { AdminAppRow } from './api'
import { pluralize } from '../../patterns/pluralize'
import { useBrand } from '../../brand'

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
  const brand = useBrand()
  const [deleteTables, setDeleteTables] = useState(false)
  return (
    <ConfirmAction
      open
      title={app.trashed_at ? `Delete ${app.name} permanently?` : `Delete ${app.name}?`}
      body={
        app.kind === 'linked'
          ? `${app.name} (${app.slug}) runs elsewhere, so only its registry entry and its collaborators are deleted. The groups that can open it are kept and get it back only if an MCP server lists it again as ${app.slug}; an app linked again by hand starts shared with nobody. This cannot be undone.`
          : `${app.name} (${app.slug}) owned by ${app.owner_email} is stopped, its service token revoked, and its drafts, files, secrets, sharing, registry entry and the code and git history ${brand.full} hosts for it deleted. This cannot be undone.`
      }
      confirmLabel={app.trashed_at ? 'Delete permanently' : 'Delete app'}
      busyLabel="Deleting…"
      busy={busy}
      onCancel={onClose}
      onConfirm={() => onConfirm(deleteTables)}
    >
      {app.tables > 0 && (
        <Checkbox checked={deleteTables} onCheckedChange={(on) => setDeleteTables(on === true)}>
          Also delete the {pluralize(app.tables, 'table')} this app collected. Left unchecked, they
          stay in the catalog.
        </Checkbox>
      )}
    </ConfirmAction>
  )
}
