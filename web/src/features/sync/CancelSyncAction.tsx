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
  onCancel: (jobId: string) => Promise<boolean>
}) {
  const [target, setTarget] = useState<JobRecord | null>(null)
  const open = target !== null && target.id === job.id
  const running = job.status === 'running'
  return (
    <>
      <Button
        type="button"
        variant="secondary"
        disabled={cancelling}
        onClick={() => setTarget(job)}
      >
        {cancelling ? 'Cancelling…' : 'Cancel sync'}
      </Button>
      <ConfirmAction
        open={open}
        title={running ? 'Cancel the running sync?' : 'Cancel the queued sync?'}
        body={
          <>
            <p>
              {running
                ? 'A Keboola extraction stops within about two minutes with the default settings. A materialized query, custom connector or table profile that is already running finishes first, and the rest of the run is skipped.'
                : 'The sync is removed from the queue. If it starts in the meantime, it is stopped like a running one.'}
            </p>
            <p>
              The scheduler starts a new sync on every tick (every 15 minutes by default), so these
              tables will most likely sync again on the next one. To keep a table from syncing, set
              its schedule to manual on the Tables page.
            </p>
          </>
        }
        confirmLabel="Cancel sync"
        cancelLabel="Keep syncing"
        busyLabel="Cancelling…"
        busy={cancelling}
        onCancel={() => setTarget(null)}
        onConfirm={() => {
          if (!target) return
          void onCancel(target.id).then((done) => {
            if (done) setTarget(null)
          })
        }}
      />
    </>
  )
}
