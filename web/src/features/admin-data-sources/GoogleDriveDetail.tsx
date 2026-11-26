import { Button } from '@keboola/design'
import { useState } from 'react'
import {
  AppLink,
  ConfirmAction,
  FactList,
  Note,
  SidePanelSection,
  StatusMark,
  Timestamp,
  type Fact,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import type { AdminDataSourcesClient } from './api'
import {
  SYNC_FAILED_TEXT,
  driveEditHref,
  driveErrorText,
  resultText,
  scheduleLabel,
} from './googleDrive'
import type { DataSource } from './types'
import { useSyncWatch } from './useSyncWatch'

export function GoogleDriveDetail({
  source,
  client,
}: {
  source: DataSource
  client: AdminDataSourcesClient
}) {
  const cell = source.drive_sync
  const [jobId, setJobId] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [confirmError, setConfirmError] = useState<string | null>(null)
  const watch = useSyncWatch(client, source.id, jobId)
  if (!cell) return null

  const start = async (force: boolean) => {
    setBusy(true)
    setConfirmError(null)
    try {
      const id = await client.syncDriveFolder(source.id, force)
      if (!id) throw new Error('The sync could not be queued.')
      setJobId(id)
      setConfirming(false)
      toast.success('Sync started. The result shows here when it finishes.')
    } catch (error) {
      const message = driveErrorText(error)
      if (force) setConfirmError(message)
      else toast.error(`Could not start the sync: ${message}`)
    } finally {
      setBusy(false)
    }
  }

  const syncing = busy || watch.running
  const facts: Fact[] = [
    {
      label: 'Folder',
      value: (
        <>
          <AppLink
            href={`https://drive.google.com/drive/folders/${encodeURIComponent(cell.folder_id)}`}
            external
          >
            {cell.folder_name || cell.folder_id}
          </AppLink>
          {' · '}
          <AppLink href={driveEditHref(source.id)}>Edit</AppLink>
        </>
      ),
    },
    { label: 'Sub-folders', value: cell.recursive ? 'Included' : 'Not included' },
    {
      label: 'Collection',
      value: cell.collection_slug ? (
        <AppLink href={`/library/${encodeURIComponent(cell.collection_slug)}`}>
          {cell.collection_name}
        </AppLink>
      ) : (
        'Not found, edit the connection to pick another'
      ),
      tone: cell.collection_slug ? undefined : 'danger',
    },
    { label: 'Sync schedule', value: scheduleLabel(cell.schedule), title: cell.schedule },
    {
      label: 'Last sync',
      value: watch.running ? (
        <StatusMark tone="running" />
      ) : watch.expired ? (
        'Still running. This is taking longer than expected.'
      ) : (
        <Timestamp value={cell.last_run_at ?? null} empty="Never" />
      ),
    },
  ]
  if (cell.last_result && !watch.running)
    facts.push({ label: 'Result', value: resultText(cell.last_result) })

  const failed = cell.last_error && !watch.running
  return (
    <>
      {failed && (
        <Note
          tone={cell.deletion_refused ? 'warn' : 'danger'}
          heading={cell.deletion_refused ? 'The last sync was stopped' : 'The last sync failed'}
          actions={[
            { label: 'Sync again', onClick: () => void start(false) },
            ...(cell.deletion_refused
              ? [{ label: 'Remove them and sync', onClick: () => setConfirming(true) }]
              : []),
          ]}
          details={{ summary: 'Details', body: cell.last_error }}
        >
          {cell.deletion_refused
            ? 'Most of the documents synced from this folder are missing from it now, so nothing was removed. Check that the folder is still shared with the service account. If the folder really shrank, remove them.'
            : SYNC_FAILED_TEXT}
        </Note>
      )}
      <SidePanelSection
        title="Google Drive folder"
        end={
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabled={syncing}
            onClick={() => void start(false)}
          >
            {syncing ? 'Syncing…' : 'Sync now'}
          </Button>
        }
      >
        <FactList facts={facts} layout="properties" label="Google Drive folder" />
      </SidePanelSection>
      <ConfirmAction
        open={confirming}
        title="Remove the documents that are gone?"
        body={`Documents that are no longer in the Drive folder are removed from “${cell.collection_name ?? 'the Collection'}”. This cannot be undone.`}
        confirmLabel="Remove and sync"
        busyLabel="Starting…"
        busy={busy}
        error={confirmError ?? undefined}
        onCancel={() => {
          setConfirming(false)
          setConfirmError(null)
        }}
        onConfirm={() => void start(true)}
      />
    </>
  )
}
