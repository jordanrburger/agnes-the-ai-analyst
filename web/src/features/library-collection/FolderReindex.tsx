import { Button } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { ApiError } from '../../api/errors'
import { ConfirmAction, Timestamp } from '../../patterns'
import type { CollectionClient } from './api'
import type { FolderReindexPanel } from './types'
import { REINDEX_FAILED, REINDEX_REFUSALS, reindexSizeText } from './words'

const POLL_MS = 2000

export interface FolderReindexProps {
  client: CollectionClient
  collectionId: string
  panel: FolderReindexPanel
  queryKey: readonly unknown[]
}

const refusalOf = (error: unknown): string => {
  if (error instanceof ApiError) {
    const detail = error.detail
    const code =
      detail !== null && typeof detail === 'object' && 'error' in detail
        ? String(detail.error)
        : undefined
    return (code && REINDEX_REFUSALS[code]) || code || `HTTP ${error.status}`
  }
  return error instanceof Error ? error.message : REINDEX_FAILED
}

export const FolderReindex = ({ client, collectionId, panel, queryKey }: FolderReindexProps) => {
  const queryClient = useQueryClient()
  const [status, setStatus] = useState<string | null>(panel.active_job_id ? 'Queued' : null)
  const [busy, setBusy] = useState(panel.active_job_id != null)
  const [confirming, setConfirming] = useState(false)
  const timer = useRef<number | undefined>(undefined)

  useEffect(() => () => window.clearTimeout(timer.current), [])

  const fail = (reason: string) => {
    setStatus(`Reindex failed: ${reason}`)
    setBusy(false)
  }

  const poll = (jobId: string) => {
    client
      .reindexStatus(collectionId, jobId)
      .then((job) => {
        if (job.state === 'done') {
          if (job.permission_check === 'waiting') {
            setStatus('Waiting for a permission check')
            setBusy(false)
            return
          }
          setStatus('Done. Reloading…')
          void queryClient.invalidateQueries({ queryKey }).then(() => {
            setStatus(null)
            setBusy(false)
          })
          return
        }
        if (job.state === 'failed') {
          fail(REINDEX_REFUSALS[job.error ?? ''] ?? REINDEX_FAILED)
          return
        }
        setStatus(job.state === 'running' ? 'Indexing…' : 'Queued')
        timer.current = window.setTimeout(() => poll(jobId), POLL_MS)
      })
      .catch((error: unknown) => fail(refusalOf(error)))
  }

  const pollActive = useRef(panel.active_job_id)
  useEffect(() => {
    if (pollActive.current) poll(pollActive.current)
    pollActive.current = null
  })

  const start = (confirmLarge: boolean) => {
    setBusy(true)
    setStatus('Queued')
    const target = panel.link ? { link: panel.link } : { path: panel.path }
    client
      .startReindex(collectionId, target, confirmLarge)
      .then((queued) => poll(queued.job_id))
      .catch((error: unknown) => fail(refusalOf(error)))
  }

  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-3">
      <Button
        type="button"
        variant="secondary"
        size="small"
        disabled={busy}
        disabledReason={confirming ? 'Confirm or cancel the reindex below.' : undefined}
        onClick={() => (panel.size_level ? setConfirming(true) : start(false))}
      >
        Reindex folder “{panel.path}”
      </Button>
      <span className="tw:text-sm tw:text-muted-foreground" role="status" aria-live="polite">
        {status ??
          (panel.up_to_date_as_of ? (
            <>
              Files up to date as of <Timestamp value={panel.up_to_date_as_of} />
            </>
          ) : (
            'Never synced'
          ))}
      </span>
      {panel.size_level && (
        <ConfirmAction
          open={confirming}
          title={`Reindex folder “${panel.path}”?`}
          body={reindexSizeText(panel.size_level, panel.files_in_folder)}
          confirmLabel="Reindex anyway"
          busy={false}
          tone={panel.size_level === 'warning' ? 'danger' : 'primary'}
          onCancel={() => setConfirming(false)}
          onConfirm={() => {
            setConfirming(false)
            start(true)
          }}
        />
      )}
    </div>
  )
}
