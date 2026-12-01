import { Button, Checkbox, Combobox, FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  AppLink,
  FactList,
  Note,
  PanelSteps,
  StateView,
  StatusMark,
  type PanelStep,
} from '../../patterns'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { humanError } from '../../api/errorMessages'
import type { AdminDataSourcesClient } from './api'
import {
  EMPTY_DRIVE_FORM,
  NEW_COLLECTION,
  DEPENDENCY_MISSING_TEXT,
  NO_PROGRESS,
  SYNC_FAILED_TEXT,
  checkConnectStep,
  checkDestinationStep,
  driveErrorText,
  driveFolderId,
  driveFormFrom,
  keyEmail,
  readServiceAccountKey,
  saveDriveConnection,
  scheduleLabel,
  scheduleOptions,
  resultText,
  type DriveForm,
  type DriveProgress,
  type DriveSetup,
} from './googleDrive'
import { useSyncWatch } from './useSyncWatch'

export type DriveEntry = { kind: 'new' } | { kind: 'edit'; connectionId: string }

export interface GoogleDrivePanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  client: AdminDataSourcesClient
  entry: DriveEntry
  uploadsShared: boolean
}

interface CollectionOption {
  id: string
  name: string
}

const NEW_OPTION: CollectionOption = { id: NEW_COLLECTION, name: 'Create a new Collection…' }

function SetupSummary({
  client,
  setup,
  form,
}: {
  client: AdminDataSourcesClient
  setup: DriveSetup & { edited: boolean }
  form: DriveForm
}) {
  const watch = useSyncWatch(client, setup.connectionId, setup.jobId)
  const raw = setup.syncError ?? (watch.finished ? watch.sync.last_error : null)
  const problem = setup.syncError
    ? 'The connection works, but the first sync could not be started. Use Sync now in the connection’s details.'
    : raw
      ? SYNC_FAILED_TEXT
      : null
  const firstSync = setup.edited ? (
    'Not started. Use Sync now in the connection’s details.'
  ) : setup.syncError ? (
    'Not started'
  ) : watch.finished ? (
    raw ? (
      'Did not finish cleanly'
    ) : watch.sync.last_result ? (
      resultText(watch.sync.last_result)
    ) : (
      'Done'
    )
  ) : watch.unrecorded ? (
    'No result was recorded for this run. Open the connection details for the last recorded result.'
  ) : watch.superseded ? (
    'A newer sync result is available in the connection details.'
  ) : watch.expired ? (
    'Couldn’t check this sync. Open the connection details to check again.'
  ) : (
    <StatusMark tone="running" />
  )
  return (
    <>
      {problem && (
        <Note tone="warn" details={raw ? { summary: 'Details', body: raw } : undefined}>
          {problem}
        </Note>
      )}
      <FactList
        label="What was set up"
        facts={[
          { label: 'Connection', value: form.name },
          { label: 'Test', value: setup.detail },
          { label: 'Folder', value: driveFolderId(form.folder) ?? form.folder },
          { label: 'Sub-folders', value: form.recursive ? 'Included' : 'Not included' },
          {
            label: 'Collection',
            value: (
              <AppLink href={`/library/${encodeURIComponent(setup.collection.slug)}`}>
                {setup.collection.name}
              </AppLink>
            ),
          },
          { label: 'Sync schedule', value: scheduleLabel(form.schedule) },
          { label: 'First sync', value: firstSync },
          {
            label: 'Sharing',
            value:
              setup.collection.created && setup.collection.visibility === 'private'
                ? 'The new Collection is private to you. Share it from the Library so people can find the documents.'
                : setup.collection.created
                  ? 'The new Collection is shared with everyone on this workspace, so they can read these documents.'
                  : 'Whoever may read the Collection can read these documents.',
          },
        ]}
      />
    </>
  )
}

export function GoogleDrivePanel({
  open,
  onOpenChange,
  client,
  entry,
  uploadsShared,
}: GoogleDrivePanelProps) {
  const queryClient = useQueryClient()
  const editId = entry.kind === 'edit' ? entry.connectionId : null
  const [form, setForm] = useState<DriveForm>(EMPTY_DRIVE_FORM)
  const [progress, setProgress] = useState<DriveProgress>(NO_PROGRESS)
  const [setup, setSetup] = useState<(DriveSetup & { edited: boolean }) | null>(null)
  const [seededFor, setSeededFor] = useState<string | null>(null)

  const existing = useQuery({
    queryKey: ['admin-source-connection', editId],
    queryFn: () => client.connection(editId ?? ''),
    enabled: open && editId !== null,
  })
  const stored = existing.data
  if (stored && seededFor !== stored.id) {
    setSeededFor(stored.id)
    setForm(driveFormFrom(stored))
  }
  const collections = useQuery({
    queryKey: ['admin-data-sources', 'collections'],
    queryFn: client.collections,
    enabled: open,
  })
  const editLoading =
    editId !== null && !stored ? (
      <StateView
        state={existing.isError ? 'failed' : 'loading'}
        message={
          existing.isError
            ? `Couldn’t load the connection: ${humanError(existing.error)}`
            : 'Loading the connection…'
        }
        action={
          existing.isError ? (
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => void existing.refetch()}
            >
              Try again
            </Button>
          ) : undefined
        }
      />
    ) : null
  const hasKey = progress.keyStored || Boolean(stored?.has_secret)
  const ownId = progress.connectionId ?? editId
  const options: CollectionOption[] = [
    NEW_OPTION,
    ...(collections.data ?? [])
      .filter((c) => {
        const feeder = (c.source as { connection_id?: unknown } | null | undefined)?.connection_id
        return !feeder || feeder === ownId || c.id === form.collection
      })
      .map((c) => ({ id: c.id, name: c.name })),
  ]
  const chosen = options.find((o) => o.id === form.collection) ?? null

  const set = (patch: Partial<DriveForm>) => setForm((f) => ({ ...f, ...patch }))
  const folderId = driveFolderId(form.folder)
  const typedKey = form.key.trim()
  const keyState = typedKey ? readServiceAccountKey(typedKey) : null
  const keyProblem = typeof keyState === 'string' ? keyState : null
  const email = typedKey ? keyEmail(typedKey) : null

  const finish = async (): Promise<string | null> => {
    if (editId !== null && !stored)
      return 'The connection has not loaded yet. Try again in a moment.'
    const problem = checkConnectStep(form, hasKey) ?? checkDestinationStep(form)
    if (problem) return problem
    let saved
    try {
      saved = await saveDriveConnection(client, form, progress, editId, setProgress)
    } catch (error) {
      return driveErrorText(error)
    }
    void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
    void queryClient.invalidateQueries({ queryKey: ['admin-source-connection'] })
    if (typedKey) {
      try {
        await client.storeSecret(saved.connectionId, typedKey, 'storage')
        setProgress((p) => ({ ...p, keyStored: true }))
      } catch (error) {
        if (editId !== null && stored)
          await client
            .updateConnection(editId, {
              name: stored.name,
              config: typeof stored.config === 'object' ? stored.config : undefined,
            })
            .catch(() => undefined)
        return driveErrorText(error)
      } finally {
        set({ key: '' })
      }
    }
    let probe
    try {
      probe = await client.testConnection(saved.connectionId)
    } catch (error) {
      return driveErrorText(error)
    }
    if (!probe.ok)
      return probe.status === 'dependency_missing'
        ? DEPENDENCY_MISSING_TEXT
        : (probe.error ?? probe.detail ?? 'Google Drive could not be reached.')
    let jobId: string | null = null
    let syncError: string | null = null
    if (editId === null) {
      try {
        jobId = await client.syncCollection(saved.connectionId, false)
      } catch (error) {
        syncError = driveErrorText(error)
      }
    }
    setSetup({
      connectionId: saved.connectionId,
      collection: saved.collection,
      detail: probe.detail ?? 'The folder is readable.',
      jobId,
      syncError,
      edited: editId !== null,
    })
    return null
  }

  const connectStep: PanelStep = {
    label: 'Connect',
    body: editLoading ?? (
      <>
        <FormGroup>
          <Label htmlFor="gd-name">Connection name</Label>
          <TextInput
            id="gd-name"
            value={form.name}
            onValueChange={(name) => set({ name })}
            placeholder="e.g. Team handbook"
            autoComplete="off"
            required
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor="gd-folder">Drive folder link or id</Label>
          <TextInput
            id="gd-folder"
            value={form.folder}
            onValueChange={(folder) => set({ folder })}
            placeholder="https://drive.google.com/drive/folders/…"
            autoComplete="off"
            spellCheck={false}
            required
          />
          <FormGroup.Help>
            {folderId
              ? `Folder id: ${folderId}`
              : 'Open the folder in Google Drive and paste the link from the address bar.'}
          </FormGroup.Help>
        </FormGroup>
        <FormGroup>
          <Checkbox
            id="gd-recursive"
            checked={form.recursive}
            onCheckedChange={(on) => set({ recursive: on === true })}
          >
            Also read the sub-folders
          </Checkbox>
        </FormGroup>
        <FormGroup>
          <Label htmlFor="gd-key">Service account key</Label>
          <TextInput
            id="gd-key"
            type="password"
            value={form.key}
            onValueChange={(key) => set({ key })}
            placeholder={
              hasKey ? 'Stored. Paste a new key to replace it.' : 'Paste the JSON key here'
            }
            autoComplete="off"
            spellCheck={false}
            required={!hasKey}
          />
          {keyProblem ? (
            <FormGroup.Error role="alert">{keyProblem}</FormGroup.Error>
          ) : (
            <FormGroup.Help>
              {email
                ? `Share the folder with ${email} as a Viewer. The key is stored in the server vault and never shown again.`
                : 'Create a service account in Google Cloud, add a JSON key to it and paste all of the key file here. Then share the folder with the account’s email as a Viewer. The key is stored in the server vault and never shown again.'}
            </FormGroup.Help>
          )}
        </FormGroup>
      </>
    ),
  }

  const destinationStep: PanelStep = {
    label: 'Destination',
    body: editLoading ?? (
      <>
        <FormGroup>
          <Label htmlFor="gd-collection">Collection</Label>
          {collections.data ? (
            <Combobox<CollectionOption>
              id="gd-collection"
              items={options}
              value={chosen}
              placeholder="Pick a Collection"
              allowClear={false}
              filter={(option, query) => matchesAllTerms(option.name, query)}
              itemToStringLabel={(option) => option.name}
              isItemEqualToValue={(a, b) => a.id === b.id}
              empty="No Collection matches that search."
              onValueChange={(next) => {
                if (next) set({ collection: next.id })
              }}
            />
          ) : collections.isError ? (
            <StateView
              state="failed"
              message={`Couldn’t load the Collections: ${humanError(collections.error)}`}
              action={
                <Button
                  type="button"
                  variant="secondary"
                  size="small"
                  onClick={() => void collections.refetch()}
                >
                  Try again
                </Button>
              }
            />
          ) : (
            <StateView state="loading" message="Loading Collections…" />
          )}
          <FormGroup.Help>
            The documents are synced into this Collection. A Collection that another connection
            feeds is not offered.
          </FormGroup.Help>
        </FormGroup>
        {form.collection === NEW_COLLECTION && (
          <FormGroup>
            <Label htmlFor="gd-new-collection">New Collection name</Label>
            <TextInput
              id="gd-new-collection"
              value={form.newCollection}
              onValueChange={(newCollection) => set({ newCollection })}
              autoComplete="off"
              required
            />
            <FormGroup.Help>
              {uploadsShared
                ? 'It is shared with everyone on this workspace right away, so they can read the synced documents.'
                : 'It starts private to you. Share it from the Library so people can find the documents.'}
            </FormGroup.Help>
          </FormGroup>
        )}
        <FormGroup>
          <Label htmlFor="gd-schedule">Sync schedule</Label>
          <Select
            id="gd-schedule"
            items={scheduleOptions(form.schedule)}
            value={form.schedule}
            onValueChange={(schedule) => schedule && set({ schedule: String(schedule) })}
          />
          <FormGroup.Help>
            Every sync reads the whole folder. A document that is no longer in it is removed from
            the Collection.
          </FormGroup.Help>
        </FormGroup>
      </>
    ),
    submitLabel: editId === null ? 'Save, test & sync' : 'Save & test',
    busyLabel: 'Saving and testing…',
  }

  const done = setup ? <SetupSummary client={client} setup={setup} form={form} /> : null

  return (
    <PanelSteps
      open={open}
      onOpenChange={(next) => {
        if (!next) {
          setSetup(null)
          setProgress(NO_PROGRESS)
          setSeededFor(null)
          setForm(EMPTY_DRIVE_FORM)
        }
        onOpenChange(next)
      }}
      title={editId === null ? 'Connect a Google Drive folder' : 'Edit the Google Drive folder'}
      subtitle="Connect a folder and a service account key, pick the Collection that receives its documents."
      label="Google Drive steps"
      steps={[
        {
          ...connectStep,
          clearsError: () => checkConnectStep(form, hasKey) === null,
          validate: () =>
            editId !== null && !stored
              ? 'The connection has not loaded yet. Try again in a moment.'
              : checkConnectStep(form, hasKey),
        },
        destinationStep,
      ]}
      finishLabel={editId === null ? 'Save, test & sync' : 'Save & test'}
      busyLabel="Saving and testing…"
      onFinish={finish}
      result={{ label: 'Done', body: done }}
    />
  )
}
