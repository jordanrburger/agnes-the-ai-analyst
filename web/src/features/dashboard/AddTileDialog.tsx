import { Button } from '@keboola/design'
import { Suspense, lazy, useState, type ComponentProps } from 'react'

import { dialogOpener, DialogShell } from '../../patterns/DialogShell'
import { StateView } from '../../patterns/StateView'

const Gallery = lazy(() => import('./AddTileGallery'))

export function AddTileDialog(props: Omit<ComponentProps<typeof Gallery>, 'restoreFocus'>) {
  const [dialog, setDialog] = useState<{ open: boolean; opener: HTMLElement | null } | null>(null)
  if (props.open !== (dialog?.open ?? false)) {
    setDialog({ open: props.open, opener: props.open ? dialogOpener() : (dialog?.opener ?? null) })
  }
  if (!props.open && !dialog) return null
  return (
    <Suspense
      fallback={
        <DialogShell
          open={props.open}
          title="Add numbers to Home"
          size="wide"
          onDismiss={props.onClose}
          body="Pick the numbers you want to see every day. Each person sees them with their own access."
          actions={
            <Button variant="primary" onClick={props.onClose}>
              Done
            </Button>
          }
        >
          <StateView state="loading" message="Finding numbers you can pin…" />
        </DialogShell>
      }
    >
      <Gallery
        {...props}
        restoreFocus={() => {
          if (dialog?.opener?.isConnected) dialog.opener.focus()
        }}
      />
    </Suspense>
  )
}
