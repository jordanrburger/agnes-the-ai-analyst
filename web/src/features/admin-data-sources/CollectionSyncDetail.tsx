import { Button, ButtonInline } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  ConfirmAction,
  FactList,
  Note,
  SidePanelSection,
  StateView,
  StatusMark,
  Timestamp,
  type Fact,
} from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { toast } from '../../patterns/toast'
import { collectionApi } from '../library-collection/api'
import { ShareDialog } from '../share-dialog/ShareDialog'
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

function CollectionReach({
  api,
  slug,
  syncing,
}: {
  api: ApiClient
  slug: string
  syncing: boolean
}) {
  const [sharing, setSharing] = useState(false)
  const page = useQuery({
    queryKey: ['admin-data-sources', 'collection-reach', slug],
    queryFn: () => collectionApi(api).page(slug, {}),
    refetchInterval: (query) => {
      if (query.state.error) return false
      const pending = query.state.data?.status_counts.some(
        ({ status, count }) => count > 0 && (status === 'pending' || status === 'processing'),
      )
      return syncing || pending ? 15000 : false
    },
  })
  const data = page.data
  return (
    <SidePanelSection
      title="Destination Collection"
      description="People with access to this Collection can search its indexed documents."
      end={
        data?.can_share ? (
          <ButtonInline onClick={() => setSharing(true)}>Manage sharing</ButtonInline>
        ) : undefined
      }
    >
      {page.isError ? (
        <StateView
          state="failed"
          message="Could not load the Collection."
          action={<ButtonInline onClick={() => void page.refetch()}>Try again</ButtonInline>}
        />
      ) : data ? (
        <FactList
          label="Destination Collection"
          layout="properties"
          facts={[
            {
              label: 'Name',
              value: <AppLink href={`/library/${encodeURIComponent(slug)}`}>{data.name}</AppLink>,
            },
            {
              label: 'Indexed documents',
              value: data.files_total_all
                ? `${formatNumber(data.files_indexed_total)} of ${formatNumber(data.files_total_all)} in this Collection`
                : 'No documents in this Collection yet',
            },
          ]}
        />
      ) : (
        <StateView state="loading" message="Loading the Collection…" />
      )}
      {data?.can_share && sharing && (
        <ShareDialog
          api={api}
          request={{
            resourceType: 'collection',
            resourceId: data.id,
            title: data.name,
            isAdmin: true,
          }}
          onClose={() => setSharing(false)}
          onDeclinesSeen={() => undefined}
          onSaved={() => {
            setSharing(false)
            void page.refetch()
          }}
        />
      )}
    </SidePanelSection>
  )
}

export function CollectionSyncDetail({
  source,
  client,
  connection,
  retryCredentials,
  api,
}: {
  source: DataSource
  client: AdminDataSourcesClient
  connection: SourceConnection | undefined
  retryCredentials: () => void
  api: ApiClient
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

  const syncing = busy || watch.pending
  const overviewIsCurrent =
    cell.last_run_at &&
    watch.sync.last_run_at &&
    Date.parse(cell.last_run_at) >= Date.parse(watch.sync.last_run_at)
  const latest = watch.finished && !overviewIsCurrent ? watch.sync : cell
  const canSync = connection?.has_secret === true
  const credential = drive ? 'Google service account key' : 'scoped API token'
  const missingCredential = `The server could not confirm a stored ${credential}. Check again, or edit the connection if it still needs one.`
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
      ? [
          { label: 'Sub-folders', value: drive.recursive ? 'Included' : 'Not included' },
          {
            label: 'Reads as',
            value:
              'The Google service account in this connection. Share the folder with its email in Google Drive.',
          },
        ]
      : [
          { label: 'Site', value: confluence?.site_url },
          {
            label: 'Reads as',
            value: confluence?.service_account_email || 'The Atlassian service account',
          },
        ]),
    ...(!cell.collection_slug
      ? [
          {
            label: 'Collection',
            value:
              !drive && confluenceScopeLocked(connection)
                ? 'Missing. Create a new connection with a separate Collection.'
                : 'Missing. Edit the connection to pick another.',
            tone: 'danger' as const,
          },
        ]
      : []),
    { label: 'Sync schedule', value: scheduleLabel(cell.schedule), title: cell.schedule },
    {
      label: 'Last sync',
      value: watch.running ? (
        <StatusMark tone="running" />
      ) : watch.expired ? (
        'Couldn’t check this sync'
      ) : (
        <Timestamp value={latest.last_run_at ?? null} empty="No completed sync yet" />
      ),
    },
  ]
  if (latest.last_result && !watch.pending && !watch.expired)
    facts.push({ label: 'Result', value: resultText(latest.last_result) })

  const failed = !watch.pending && !watch.expired && latest.last_error
  const deletionRefused = cell.deletion_refused && cell.last_error === latest.last_error
  return (
    <>
      {failed && (
        <Note
          tone={deletionRefused ? 'warn' : 'danger'}
          heading={deletionRefused ? 'The last sync was stopped' : 'The last sync failed'}
          actions={
            canSync
              ? [
                  { label: 'Sync again', onClick: () => void start(false) },
                  ...(deletionRefused
                    ? [{ label: 'Remove them and sync', onClick: () => setConfirming(true) }]
                    : []),
                ]
              : undefined
          }
          details={{ summary: 'Details', body: failed }}
        >
          {deletionRefused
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
            disabledReason={canSync ? undefined : missingCredential}
            onClick={() => void start(false)}
          >
            {watch.expired && watch.pending ? 'Checking sync…' : syncing ? 'Syncing…' : 'Sync now'}
          </Button>
        }
      >
        {!canSync && (
          <Note tone="neutral" actions={[{ label: 'Check again', onClick: retryCredentials }]}>
            {missingCredential}
          </Note>
        )}
        <FactList facts={facts} layout="properties" label={title} />
      </SidePanelSection>
      {cell.collection_slug && (
        <CollectionReach api={api} slug={cell.collection_slug} syncing={watch.running || busy} />
      )}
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
