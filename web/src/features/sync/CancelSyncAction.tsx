import { Button } from '@keboola/design'
import { useState } from 'react'
import { ConfirmAction } from '../../patterns'
import type { JobRecord } from './types'

export function CancelSyncAction({
  job,
  cancelling,
  onCancel,
}: {
  job: JobRecord
  cancelling: boolean
  onCancel: () => Promise<boolean>
}) {
  const [open, setOpen] = useState(false)
  const running = job.status === 'running'
  return (
    <>
      <Button type="button" variant="secondary" disabled={cancelling} onClick={() => setOpen(true)}>
        {cancelling ? 'Cancelling…' : 'Cancel sync'}
      </Button>
      <ConfirmAction
        open={open}
        title={running ? 'Cancel the running sync?' : 'Cancel the queued sync?'}
        body={
          <>
            <p>
              {running
                ? 'The extraction stops within about two minutes. Tables keep the data of their last finished sync, and what this run downloaded so far is discarded.'
                : 'The sync is removed from the queue before it starts.'}
            </p>
            <p>
              A new sync starts every 15 minutes, so these tables will most likely sync again on the
              next run. To keep a table from syncing, set its schedule to manual on the Tables page.
            </p>
          </>
        }
        confirmLabel="Cancel sync"
        cancelLabel="Keep syncing"
        busyLabel="Cancelling…"
        busy={cancelling}
        onCancel={() => setOpen(false)}
        onConfirm={() => {
          void onCancel().then((done) => {
            if (done) setOpen(false)
          })
        }}
      />
    </>
  )
}
