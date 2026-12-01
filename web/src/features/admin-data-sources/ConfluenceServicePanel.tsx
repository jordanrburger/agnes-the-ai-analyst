import { Button, Combobox, FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  AppLink,
  FactList,
  Note,
  PanelSteps,
  SidePanel,
  StateView,
  StatusMark,
} from '../../patterns'
import { matchesAllTerms } from '../../patterns/quickFilter'
import type { AdminDataSourcesClient } from './api'
import {
  CONFLUENCE_SYNC_FAILED,
  confluenceErrorText,
  confluenceScopeLocked,
} from './confluenceService'
import { DEFAULT_SCHEDULE, NEW_COLLECTION, resultText, scheduleOptions } from './googleDrive'
import type { CreatedCollection, SourceConnection } from './types'
import { syncRecord, useSyncWatch } from './useSyncWatch'

const scopeFields = [
  {
    key: 'site_url',
    label: 'Confluence site URL',
    placeholder: 'https://example.atlassian.net',
    type: 'url',
  },
  {
    key: 'cloud_id',
    label: 'Atlassian Cloud ID',
    help: 'Use the Cloud ID shown in Site settings for this Atlassian site.',
  },
  { key: 'space_id', label: 'Space ID', help: 'Use the numeric ID in the space details.' },
  { key: 'service_account_email', label: 'Service account email', type: 'email' },
] as const

interface Setup {
  id: string
  collection: CreatedCollection
  jobId: string | null
  syncError: string | null
}

interface ReadyProps {
  client: AdminDataSourcesClient
  onClose: () => void
  existing?: SourceConnection
  canCreatePrivate: boolean
  viewerId: string | null
}

function SetupResult({ client, setup }: { client: AdminDataSourcesClient; setup: Setup }) {
  const watch = useSyncWatch(client, setup.id, setup.jobId)
  return (
    <>
      {setup.syncError && (
        <Note tone="warn" details={{ summary: 'Details', body: setup.syncError }}>
          The connection works, but the first sync did not start. Select Sync now in the connection
          details.
        </Note>
      )}
      {watch.finished && watch.sync.last_error && (
        <Note tone="warn" details={{ summary: 'Details', body: watch.sync.last_error }}>
          {CONFLUENCE_SYNC_FAILED}
        </Note>
      )}
      <FactList
        label="What was set up"
        facts={[
          {
            label: 'Connection',
            value: (
              <AppLink href={`/admin/data-sources?source=${encodeURIComponent(setup.id)}`}>
                Open connection
              </AppLink>
            ),
          },
          {
            label: 'Collection',
            value: setup.collection.slug ? (
              <AppLink href={`/library/${encodeURIComponent(setup.collection.slug)}`}>
                {setup.collection.name}
              </AppLink>
            ) : (
              setup.collection.name
            ),
          },
          ...(setup.jobId
            ? [
                {
                  label: 'First sync',
                  value: watch.running ? (
                    <StatusMark tone="running" />
                  ) : watch.unrecorded ? (
                    'No result was recorded for this run. Open the connection details for the last recorded result.'
                  ) : watch.superseded ? (
                    'A newer sync result is available in the connection details.'
                  ) : watch.expired ? (
                    'Couldn’t check this sync. Open the connection details to check again.'
                  ) : watch.sync.last_error ? (
                    'Did not finish cleanly'
                  ) : watch.sync.last_result ? (
                    resultText(watch.sync.last_result)
                  ) : (
                    'Done'
                  ),
                },
              ]
            : []),
        ]}
      />
    </>
  )
}

function ServiceForm({ client, onClose, existing, canCreatePrivate, viewerId }: ReadyProps) {
  const queryClient = useQueryClient()
  const config = existing?.config && typeof existing.config === 'object' ? existing.config : {}
  const [name, setName] = useState(existing?.name ?? '')
  const [scope, setScope] = useState({
    site_url: String(config.site_url ?? ''),
    cloud_id: String(config.cloud_id ?? ''),
    space_id: String(config.space_id ?? ''),
    service_account_email: String(config.service_account_email ?? ''),
  })
  const [token, setToken] = useState('')
  const [connectionId, setConnectionId] = useState(existing?.id ?? null)
  const [hasToken, setHasToken] = useState(Boolean(existing?.has_secret))
  const boundCollectionId = String(config.collection_id ?? '')
  const [collectionId, setCollectionId] = useState(boundCollectionId)
  const [newName, setNewName] = useState('')
  const [created, setCreated] = useState<CreatedCollection>()
  const [schedule, setSchedule] = useState(String(config?.schedule ?? DEFAULT_SCHEDULE))
  const [setup, setSetup] = useState<Setup | null>(null)
  const [dirty, setDirty] = useState(false)
  const [showScopeErrors, setShowScopeErrors] = useState(false)
  const lockedScope = hasToken || confluenceScopeLocked(existing)
  const syncRequested = !existing || (!existing.has_secret && !syncRecord(existing).last_result)
  const collections = useQuery({
    queryKey: ['admin-data-sources', 'collections'],
    queryFn: client.collections,
  })
  const destinations: CreatedCollection[] = (collections.data ?? []).filter(
    ({ source, id, created_by }) =>
      id === boundCollectionId || (!source && !!viewerId && created_by === viewerId),
  )
  if (boundCollectionId && !destinations.some(({ id }) => id === boundCollectionId))
    destinations.push({ id: boundCollectionId, name: 'Current Collection', slug: '' })
  const options = [
    ...(canCreatePrivate && (!created || created.visibility === 'private')
      ? [{ id: NEW_COLLECTION, name: created?.name ?? 'Create a private Collection…' }]
      : []),
    ...destinations,
  ]
  const selected = options.find(({ id }) => id === collectionId) ?? null
  const scopeErrors = {
    site_url: /^https:\/\/[a-z0-9][a-z0-9-]*\.atlassian\.net\/?$/i.test(scope.site_url.trim())
      ? null
      : 'Enter your Atlassian site URL, for example https://example.atlassian.net.',
    cloud_id: /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(scope.cloud_id.trim())
      ? null
      : 'Enter the Cloud ID for this Atlassian site.',
    space_id: /^\d{1,32}$/.test(scope.space_id.trim()) ? null : 'Enter the numeric space ID.',
    service_account_email: null,
  }
  const invalidScope = Object.values(scopeErrors).some(Boolean)

  const save = async () => {
    const collectionName = newName.trim()
    if (collectionId === NEW_COLLECTION && !collectionName) return 'Name the private Collection.'
    try {
      let destination: CreatedCollection | undefined
      if (collectionId === NEW_COLLECTION) {
        if (!canCreatePrivate) return 'Choose an empty, private Collection you own.'
        destination = created
        if (!destination) {
          destination = await client.createCollection(collectionName)
          setCreated(destination)
        }
        if (destination.visibility !== 'private') {
          setCollectionId('')
          return 'Choose an empty, private Collection you own.'
        }
      } else {
        destination = destinations.find(({ id }) => id === collectionId)
      }
      if (!destination) return 'Choose an available Collection.'

      const nativeConfig = {
        ...Object.fromEntries(Object.entries(scope).map(([key, value]) => [key, value.trim()])),
        site_url: scope.site_url.trim().toLowerCase(),
        collection_id: destination.id,
        schedule,
      }
      const settings = { name: name.trim(), config: nativeConfig }
      const connection = connectionId
        ? await client.updateConnection(connectionId, settings)
        : await client.createCollectionSyncConnection(
            'confluence_service',
            settings.name,
            nativeConfig,
          )
      setConnectionId(connection.id)
      if (token.trim()) {
        await client.storeSecret(connection.id, token.trim(), 'storage')
        setHasToken(true)
        setToken('')
      }
      const probe = await client.testConnection(connection.id)
      if (!probe.ok)
        return probe.error ?? probe.detail ?? 'Check that the service account can read this space.'
      let jobId: string | null = null
      let syncError: string | null = null
      if (syncRequested) {
        try {
          jobId = await client.syncCollection(connection.id, false)
          if (!jobId) syncError = 'The sync could not be queued.'
        } catch (error) {
          syncError = confluenceErrorText(error)
        }
      }
      setSetup({ id: connection.id, collection: destination, jobId, syncError })
      setDirty(false)
      return null
    } catch (error) {
      return confluenceErrorText(error)
    } finally {
      void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
      void queryClient.invalidateQueries({ queryKey: ['admin-source-connection'] })
    }
  }

  const finishLabel = syncRequested ? 'Save, test & sync' : 'Save & test'
  return (
    <PanelSteps
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
      dirty={dirty}
      title={existing ? 'Edit Confluence service connection' : 'Connect a Confluence space'}
      label="Confluence connection steps"
      steps={[
        {
          label: 'Connect',
          body: (
            <>
              {lockedScope && (
                <Note tone="neutral">
                  To use a different space or service account, create a connection with a separate
                  Collection.
                </Note>
              )}
              <FormGroup>
                <Label htmlFor="cf-name">Connection name</Label>
                <TextInput
                  id="cf-name"
                  value={name}
                  maxLength={255}
                  required
                  onValueChange={(value) => {
                    setName(value)
                    setDirty(true)
                  }}
                />
              </FormGroup>
              {scopeFields.map((field) => (
                <FormGroup key={field.key}>
                  <Label htmlFor={`cf-${field.key}`}>{field.label}</Label>
                  <TextInput
                    id={`cf-${field.key}`}
                    value={scope[field.key]}
                    disabled={lockedScope}
                    aria-invalid={showScopeErrors && Boolean(scopeErrors[field.key])}
                    aria-describedby={
                      showScopeErrors && scopeErrors[field.key]
                        ? `cf-${field.key}-error`
                        : undefined
                    }
                    type={'type' in field ? field.type : 'text'}
                    placeholder={'placeholder' in field ? field.placeholder : undefined}
                    onValueChange={(value) => {
                      setScope((prev) => ({ ...prev, [field.key]: value }))
                      setDirty(true)
                    }}
                    autoComplete="off"
                    spellCheck={false}
                    required
                  />
                  {showScopeErrors && scopeErrors[field.key] ? (
                    <FormGroup.Error id={`cf-${field.key}-error`}>
                      {scopeErrors[field.key]}
                    </FormGroup.Error>
                  ) : (
                    'help' in field && <FormGroup.Help>{field.help}</FormGroup.Help>
                  )}
                </FormGroup>
              ))}
              <FormGroup>
                <Label htmlFor="cf-token">Scoped API token</Label>
                <TextInput
                  id="cf-token"
                  value={token}
                  onValueChange={(value) => {
                    setToken(value)
                    setDirty(true)
                  }}
                  type="password"
                  placeholder={hasToken ? 'Stored in the vault' : undefined}
                  autoComplete="new-password"
                  spellCheck={false}
                  required={!hasToken}
                />
                <FormGroup.Help>
                  Give the service account access to the space and its token permission to read
                  Confluence spaces and pages. The token is stored in the vault.
                </FormGroup.Help>
              </FormGroup>
            </>
          ),
          clearsError: (message) => message === 'Check the highlighted fields.' && !invalidScope,
          validate: () => {
            if (!name.trim()) return 'Name the connection.'
            if (invalidScope) {
              setShowScopeErrors(true)
              return 'Check the highlighted fields.'
            }
            if (!hasToken && !token.trim()) return 'Enter the service account’s scoped API token.'
            return null
          },
        },
        {
          label: 'Destination',
          body: (
            <>
              {created && created.visibility !== 'private' && (
                <Note tone="warn">
                  Workspace settings shared the Collection you created. To use it, open{' '}
                  <AppLink href={`/library/${encodeURIComponent(created.slug)}`}>
                    {created.name}
                  </AppLink>{' '}
                  and remove its sharing grants. You can also choose another private Collection you
                  own.
                </Note>
              )}
              <Note tone="neutral">
                {!lockedScope && 'Start with a private, empty Collection you own. '}
                Anyone with Collection access can search the pages the service account syncs.
              </Note>
              <FormGroup>
                <Label htmlFor="cf-collection">Collection</Label>
                {collections.data ? (
                  <Combobox
                    id="cf-collection"
                    items={options}
                    value={selected}
                    disabled={lockedScope}
                    placeholder="Pick a Collection you own"
                    allowClear={false}
                    filter={(option, query) => matchesAllTerms(option.name, query)}
                    itemToStringLabel={(option) => option.name}
                    isItemEqualToValue={(a, b) => a.id === b.id}
                    empty="No Collection matches that search."
                    onValueChange={(next) => {
                      if (next) {
                        setCollectionId(next.id)
                        setDirty(true)
                      }
                    }}
                  />
                ) : (
                  <StateView
                    state={collections.isError ? 'failed' : 'loading'}
                    message={
                      collections.isError
                        ? 'Couldn’t load the Collections.'
                        : 'Loading Collections…'
                    }
                    action={
                      collections.isError ? (
                        <Button variant="secondary" onClick={() => void collections.refetch()}>
                          Try again
                        </Button>
                      ) : undefined
                    }
                  />
                )}
                {!canCreatePrivate && !lockedScope && (
                  <FormGroup.Help>
                    New Collections on this workspace are automatically shared. Choose a private,
                    empty Collection you own.
                  </FormGroup.Help>
                )}
              </FormGroup>
              {collectionId === NEW_COLLECTION && !created && (
                <FormGroup>
                  <Label htmlFor="cf-new-collection">New Collection name</Label>
                  <TextInput
                    id="cf-new-collection"
                    value={newName}
                    maxLength={255}
                    disabled={lockedScope}
                    required
                    onValueChange={(value) => {
                      setNewName(value)
                      setDirty(true)
                    }}
                  />
                </FormGroup>
              )}
              <FormGroup>
                <Label htmlFor="cf-schedule">Sync schedule</Label>
                <Select
                  id="cf-schedule"
                  items={scheduleOptions(schedule)}
                  value={schedule}
                  onValueChange={(value) => {
                    if (value) {
                      setSchedule(String(value))
                      setDirty(true)
                    }
                  }}
                />
              </FormGroup>
            </>
          ),
          submitLabel: finishLabel,
        },
      ]}
      finishLabel={finishLabel}
      busyLabel="Saving and testing…"
      onFinish={save}
      result={{ label: 'Done', body: setup ? <SetupResult client={client} setup={setup} /> : null }}
    />
  )
}

export function ConfluenceServicePanel({
  connectionId,
  ...form
}: Omit<ReadyProps, 'existing'> & { connectionId: string | null }) {
  const existing = useQuery({
    queryKey: ['admin-source-connection', connectionId],
    queryFn: () => form.client.connection(connectionId ?? ''),
    enabled: connectionId !== null,
  })
  if (!connectionId || existing.data?.source_type === 'confluence_service')
    return <ServiceForm {...form} existing={existing.data} />

  const failed = existing.isError || existing.data !== undefined
  return (
    <SidePanel
      open
      onOpenChange={(open) => {
        if (!open) form.onClose()
      }}
      title="Edit Confluence service connection"
    >
      <StateView
        state={failed ? 'failed' : 'loading'}
        message={
          failed ? 'Couldn’t load this Confluence service connection.' : 'Loading the connection…'
        }
        action={
          existing.isError ? (
            <Button variant="secondary" onClick={() => void existing.refetch()}>
              Try again
            </Button>
          ) : undefined
        }
      />
    </SidePanel>
  )
}
