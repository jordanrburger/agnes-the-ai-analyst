import { Button } from '@keboola/design'
import { DialogShell } from '../../patterns/DialogShell'

export function DeleteAppChoiceDialog({
  open,
  appName,
  busy,
  onTrash,
  onDelete,
  onCancel,
}: {
  open: boolean
  appName: string
  busy: boolean
  onTrash: () => void
  onDelete: () => void
  onCancel: () => void
}) {
  return (
    <DialogShell
      open={open}
      title={`Remove “${appName}”?`}
      body="Move it to trash to take it back later, or delete it permanently."
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button variant="danger" onClick={onDelete} disabled={busy}>
            Delete permanently…
          </Button>
          <Button variant="primary" onClick={onTrash} disabled={busy}>
            {busy ? 'Moving…' : 'Move to trash'}
          </Button>
        </>
      }
    >
      <p>
        <strong>Move to trash</strong> stops the app and hides it from everyone but you and the
        admins. Its code, deployments, secrets, files and the data it collected are kept, and you
        can restore it from the Trash in Artifacts. Drafts are deleted. The slug stays reserved
        while the app is in trash, and trash is emptied automatically after the retention period.
      </p>
      <p>
        <strong>Delete permanently</strong> removes the app, its code, deployments, secrets, files
        and sharing for good. The data it collected stays unless you choose to delete it in the next
        step.
      </p>
    </DialogShell>
  )
}
