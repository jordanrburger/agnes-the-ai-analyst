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
import {
  CONFLUENCE_SYNC_FAILED,
  confluenceEditHref,
  confluenceErrorText,
  confluenceScopeLocked,
} from './confluenceService'
import type { DataSource, SourceConnection } from './types'
import { useSyncWatch } from './useSyncWatch'

export function CollectionSyncDetail({
  source,
  client,
  connection,
}: {
  source: DataSource
  client: AdminDataSourcesClient
  connection: SourceConnection | undefined
}) {
  const drive = source.drive_sync
  const confluence = source.confluence_sync
  const cell = drive ?? confluence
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
      const id = await client.syncCollection(source.id, force)
      if (!id) throw new Error('The sync could not be queued.')
      setJobId(id)
      setConfirming(false)
      toast.success('Sync started. The result shows here when it finishes.')
    } catch (error) {
      const message = drive ? driveErrorText(error) : confluenceErrorText(error)
      if (force) setConfirmError(message)
      else toast.error(`Could not start the sync: ${message}`)
    } finally {
      setBusy(false)
    }
  }

  const syncing = busy || watch.running
  const canSync = Boolean(drive) || connection?.has_secret === true
  const title = drive ? 'Google Drive folder' : 'Confluence space'
  const editHref = drive ? driveEditHref(source.id) : confluenceEditHref(source.id)
  const scope = drive ? 'folder' : 'space'
  const facts: Fact[] = [
    {
      label: drive ? 'Folder' : 'Space ID',
      value: (
        <>
          {drive ? (
            <AppLink
              href={`https://drive.google.com/drive/folders/${encodeURIComponent(drive.folder_id)}`}
              external
            >
              {drive.folder_name || drive.folder_id}
            </AppLink>
          ) : (
            confluence?.space_id
          )}
          {' · '}
          <AppLink href={editHref}>Edit</AppLink>
        </>
      ),
    },
    ...(drive
      ? [{ label: 'Sub-folders', value: drive.recursive ? 'Included' : 'Not included' }]
      : [
          { label: 'Site', value: confluence?.site_url },
          { label: 'Service account', value: confluence?.service_account_email },
        ]),
    {
      label: 'Collection',
      value: cell.collection_slug ? (
        <AppLink href={`/library/${encodeURIComponent(cell.collection_slug)}`}>
          {cell.collection_name}
        </AppLink>
      ) : !drive && confluenceScopeLocked(connection) ? (
        'Missing. Create a new connection with a separate Collection.'
      ) : (
        'Missing. Edit the connection to pick another.'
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
          actions={
            canSync
              ? [
                  { label: 'Sync again', onClick: () => void start(false) },
                  ...(cell.deletion_refused
                    ? [{ label: 'Remove them and sync', onClick: () => setConfirming(true) }]
                    : []),
                ]
              : undefined
          }
          details={{ summary: 'Details', body: cell.last_error }}
        >
          {cell.deletion_refused
            ? `More than half of the synced documents are missing from this ${scope}. Check that the service account still has access. If the documents were removed at the source, confirm their removal here.`
            : drive
              ? SYNC_FAILED_TEXT
              : CONFLUENCE_SYNC_FAILED}
        </Note>
      )}
      <SidePanelSection
        title={title}
        end={
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabled={syncing}
            disabledReason={
              canSync ? undefined : 'Edit the connection to add its scoped API token.'
            }
            onClick={() => void start(false)}
          >
            {syncing ? 'Syncing…' : 'Sync now'}
          </Button>
        }
      >
        {!canSync && (
          <Note tone="neutral">
            Edit the connection to add its scoped API token before syncing.
          </Note>
        )}
        <FactList facts={facts} layout="properties" label={title} />
      </SidePanelSection>
      <ConfirmAction
        open={confirming}
        title="Remove the documents that are gone?"
        body={`Documents that are no longer in the ${scope} are removed from “${cell.collection_name ?? 'the Collection'}”. This cannot be undone.`}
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
