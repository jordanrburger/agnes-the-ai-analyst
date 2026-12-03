import { Button } from '@keboola/design'
import { Suspense, lazy, useState, type ComponentProps } from 'react'

import { DialogShell } from '../../patterns/DialogShell'
import { StateView } from '../../patterns/StateView'

const Gallery = lazy(() => import('./AddTileGallery'))

export function AddTileDialog(props: ComponentProps<typeof Gallery>) {
  const [opened, setOpened] = useState(false)
  if (props.open && !opened) setOpened(true)
  if (!props.open && !opened) return null
  return (
    <Suspense
      fallback={
        <DialogShell
          open={props.open}
          title="Add numbers to Home"
          size="wide"
          onDismiss={props.onClose}
          actions={
            <Button variant="secondary" onClick={props.onClose}>
              Close
            </Button>
          }
        >
          <StateView state="loading" message="Finding numbers you can pin…" />
        </DialogShell>
      }
    >
      <Gallery {...props} />
    </Suspense>
  )
}
