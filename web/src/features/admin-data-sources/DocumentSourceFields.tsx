import {
  Button,
  ButtonInline,
  Combobox,
  FormGroup,
  Label,
  Select,
  TextInput,
} from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import type { AdminDataSourcesClient } from './api'
import {
  AppLink,
  DialogShell,
  FactList,
  matchesAllTerms,
  Note,
  ResourceChip,
  StateView,
  type Fact,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { configOf } from './SourceActions'
import {
  CONFLUENCE_DOWNLOAD_HOSTS,
  DOCUMENT_FIELDS,
  DOCUMENT_SCHEDULES,
  DOWNLOAD_HOSTS_ERROR,
  LEGACY_GPU_PREPARATION,
  PREPARATION_PROFILES,
  configuredPreparationProfile,
  confluenceDownloadHostsText,
  isSharePointFolderField,
  parseConfluenceDownloadHosts,
  preparationProfile,
  updateConfluenceDownloadHosts,
  type DocumentDraft,
  type DocumentSourceType,
} from './documentSources'

export function DocumentPreparationHelp({ sharePoint = false }: { sharePoint?: boolean }) {
  return (
    <>
      Both profiles read text already in PDFs. Docling uses the isolated CPU OCR worker for scanned
      pages unless the operator has prepared those pages in advance. If neither is available, a PDF
      with pages that need OCR reports a conversion failure. See the{' '}
      <AppLink
        external
        href={
          sharePoint
            ? '/documentation/admin-sharepoint#choose-what-to-connect'
            : '/documentation/files-and-access#prepare-scanned-pdfs'
        }
      >
        OCR setup requirements
      </AppLink>
      . Changing between Standard and Docling reprocesses all documents in{' '}
      {sharePoint
        ? 'the selected scope on the next scheduled crawl'
        : 'this source on the next sync'}
      .
    </>
  )
}

interface CollectionOption {
  value: string
  label: string
}

interface SharePointFolderOption extends CollectionOption {
  collectionId: string
}

export function useSharePointFolders(
  client: AdminDataSourcesClient,
  connectionId: string,
  enabled: boolean,
) {
  const connections = useQuery({
    queryKey: ['admin-data-sources', 'sharepoint-connections'],
    queryFn: () => client.connections('sharepoint'),
    enabled,
  })
  const scopes = useQuery({
    queryKey: ['admin-data-sources', 'sp-scopes', connectionId, 'document-reader'],
    queryFn: () => client.documentReaderFolders(connectionId),
    enabled:
      enabled && connections.isSuccess && connections.data.some((row) => row.id === connectionId),
  })
  const folders: SharePointFolderOption[] = (scopes.data ?? []).map((scope) => ({
    value: scope.source_scope_id,
    label: scope.display_path,
    collectionId: scope.collection_id,
  }))
  return { connections, scopes, folders }
}

function ScopePicker<T extends CollectionOption>({
  label,
  id,
  placeholder,
  items,
  selected,
  onChange,
  error,
  help,
}: {
  label: string
  id: string
  placeholder: string
  items: T[]
  selected: string
  onChange: (option: T) => void
  error?: string
  help?: string
}) {
  const value = items.find((option) => option.value === selected) ?? null
  const describedBy = [error && `${id}-error`, help && `${id}-help`].filter(Boolean).join(' ')
  return (
    <FormGroup state={error ? 'error' : 'default'}>
      <Label htmlFor={id}>{label}</Label>
      <Combobox<T>
        id={id}
        placeholder={placeholder}
        items={items}
        value={value}
        aria-required="true"
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy || undefined}
        allowClear={false}
        filter={(option, query) => matchesAllTerms(option.label, query)}
        itemToStringLabel={(option) => option.label}
        isItemEqualToValue={(a, b) => a.value === b.value}
        onValueChange={(option) => {
          if (option) onChange(option)
        }}
      />
      {error && <FormGroup.Error id={`${id}-error`}>{error}</FormGroup.Error>}
      {help && <FormGroup.Help id={`${id}-help`}>{help}</FormGroup.Help>}
    </FormGroup>
  )
}

function SharePointFolderFields({
  catalog,
  value,
  onChange,
  errors,
}: {
  catalog: ReturnType<typeof useSharePointFolders>
  value: DocumentDraft
  onChange: (draft: DocumentDraft) => void
  errors: Record<string, string>
}) {
  const { connections, scopes, folders } = catalog
  if (connections.isPending)
    return <StateView state="loading" message="Loading SharePoint connections…" />
  if (connections.isError)
    return (
      <Note tone="warn" action={{ label: 'Try again', onClick: () => void connections.refetch() }}>
        Could not load SharePoint connections.
      </Note>
    )
  const connectionOptions = (connections.data ?? []).map((row) => ({
    value: row.id,
    label: row.name,
  }))
  if (connectionOptions.length === 0)
    return (
      <Note
        tone="neutral"
        action={{ label: 'Reload connections', onClick: () => void connections.refetch() }}
      >
        <AppLink external href="/documentation/admin-sharepoint#choose-what-to-connect">
          Add a SharePoint connection and confirm a folder
        </AppLink>
        , then reload the list.
      </Note>
    )
  const connectionId = value.fields.sharepoint_connection_id ?? ''
  const selectedConnection = connectionOptions.some((option) => option.value === connectionId)
  const folderId = value.fields.source_scope_id ?? ''
  return (
    <>
      <ScopePicker
        label="SharePoint connection"
        id="document-source-sharepoint-connection"
        placeholder="Choose a SharePoint connection"
        items={connectionOptions}
        selected={connectionId}
        error={
          connectionId && !selectedConnection
            ? 'Choose an available SharePoint connection.'
            : errors.sharepoint_connection_id
        }
        onChange={(option) => {
          if (option.value === connectionId) return
          onChange({
            ...value,
            fields: {
              ...value.fields,
              sharepoint_connection_id: option.value,
              source_scope_id: '',
              site_host: '',
            },
          })
        }}
      />
      {selectedConnection &&
        (scopes.isPending ? (
          <StateView state="loading" message="Loading confirmed SharePoint folders…" />
        ) : scopes.isError ? (
          <Note tone="warn" action={{ label: 'Try again', onClick: () => void scopes.refetch() }}>
            Could not load confirmed SharePoint folders.
          </Note>
        ) : folders.length === 0 ? (
          <Note
            tone="neutral"
            action={{ label: 'Reload folders', onClick: () => void scopes.refetch() }}
          >
            This connection has no confirmed folders eligible for reader access. A folder needs an
            active original collection and compatible settings. Choose another connection or{' '}
            <AppLink external href="/documentation/admin-sharepoint#choose-what-to-connect">
              review its folder settings
            </AppLink>
            .
          </Note>
        ) : (
          <ScopePicker
            label="Confirmed folder"
            id="document-source-sharepoint-folder"
            placeholder="Choose a confirmed folder"
            items={folders}
            selected={folderId}
            error={
              folderId && !folders.some((folder) => folder.value === folderId)
                ? 'Choose an available SharePoint folder.'
                : errors.source_scope_id
            }
            onChange={(folder) =>
              onChange({
                ...value,
                fields: { ...value.fields, source_scope_id: folder.value },
              })
            }
          />
        ))}
    </>
  )
}

function DocumentSourceTextField({
  id,
  field,
  value,
  onChange,
  error,
  readOnly,
}: {
  id: string
  field: (typeof DOCUMENT_FIELDS)[DocumentSourceType][number]
  value: string
  onChange: (value: string) => void
  error?: string
  readOnly?: boolean
}) {
  const describedBy = [error && `${id}-error`, field.hint && `${id}-help`].filter(Boolean).join(' ')
  return (
    <FormGroup state={error ? 'error' : 'default'}>
      <Label htmlFor={id}>
        {field.label}
        {field.optional ? ' (optional)' : ''}
      </Label>
      <FormGroup.TextInput
        id={id}
        required={!field.optional}
        spellCheck={false}
        autoComplete="off"
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy || undefined}
        readOnly={readOnly}
        value={value}
        onValueChange={onChange}
      />
      {error && <FormGroup.Error id={`${id}-error`}>{error}</FormGroup.Error>}
      {field.hint && <FormGroup.Help id={`${id}-help`}>{field.hint}</FormGroup.Help>}
    </FormGroup>
  )
}

export function DocumentSourceFields({
  catalog,
  kind,
  value,
  onChange,
  collections,
  loading,
  failed,
  errors,
  retry,
}: {
  catalog: ReturnType<typeof useSharePointFolders>
  kind: DocumentSourceType
  value: DocumentDraft
  onChange: (draft: DocumentDraft) => void
  collections: CollectionOption[]
  loading: boolean
  retry: () => void
  errors: Record<string, string>
  failed: boolean
}) {
  const sharePoint = kind === 'sharepoint_documents'
  const currentFolder = catalog.folders.find(
    (folder) => folder.value === value.fields.source_scope_id,
  )
  const destinations = collections.filter(
    (collection) => collection.value !== currentFolder?.collectionId,
  )
  const fallbackDestinationError = !sharePoint || value.collection_id ? errors.collection_id : null
  return (
    <>
      <FormGroup state={errors.name ? 'error' : 'default'}>
        <Label htmlFor="document-source-name">Connection name</Label>
        <TextInput
          id="document-source-name"
          required
          value={value.name}
          onValueChange={(name) => onChange({ ...value, name })}
        />
        {errors.name && <FormGroup.Error>{errors.name}</FormGroup.Error>}
      </FormGroup>
      {sharePoint && (
        <SharePointFolderFields
          catalog={catalog}
          value={value}
          onChange={onChange}
          errors={errors}
        />
      )}
      {DOCUMENT_FIELDS[kind]
        .filter((field) => !isSharePointFolderField(field.key))
        .map((field) => (
          <DocumentSourceTextField
            key={field.key}
            id={`document-source-${field.key}`}
            field={field}
            value={value.fields[field.key] ?? ''}
            onChange={(next) =>
              onChange({ ...value, fields: { ...value.fields, [field.key]: next } })
            }
            error={errors[field.key]}
          />
        ))}
      {sharePoint && !loading && !failed && destinations.length > 0 ? (
        <ScopePicker
          label="Destination collection"
          id="document-source-collection"
          placeholder="Choose a collection"
          items={destinations}
          selected={value.collection_id}
          error={
            currentFolder?.collectionId === value.collection_id
              ? 'The selected folder uses this collection. Choose a separate destination.'
              : errors.collection_id
          }
          help="Choose a separate empty collection for reader access. The folder’s existing collection belongs to its original connection."
          onChange={(option) => onChange({ ...value, collection_id: option.value })}
        />
      ) : (
        <FormGroup state={fallbackDestinationError ? 'error' : 'default'}>
          {!sharePoint && (
            <>
              <Label htmlFor="document-source-collection">Destination collection</Label>
              <Select
                id="document-source-collection"
                placeholder="Choose a collection"
                items={destinations}
                value={
                  destinations.find((option) => option.value === value.collection_id)?.value ?? ''
                }
                state={fallbackDestinationError ? 'error' : 'default'}
                aria-invalid={fallbackDestinationError ? true : undefined}
                aria-describedby={
                  fallbackDestinationError ? 'document-source-collection-error' : undefined
                }
                onValueChange={(collection_id: string) => onChange({ ...value, collection_id })}
              />
            </>
          )}
          {fallbackDestinationError && (
            <FormGroup.Error id="document-source-collection-error">
              {fallbackDestinationError}
            </FormGroup.Error>
          )}
          {loading ? (
            <StateView state="loading" message="Loading collections…" />
          ) : failed ? (
            <Note tone="warn" action={{ label: 'Try again', onClick: retry }}>
              Could not load collections.
            </Note>
          ) : destinations.length === 0 ? (
            <Note tone="neutral" action={{ label: 'Reload collections', onClick: retry }}>
              {sharePoint
                ? 'Create a separate empty collection in Library, then reload the list.'
                : 'Ask your administrator to create a dedicated collection, then reload the list.'}
            </Note>
          ) : (
            <FormGroup.Help>Choose an empty collection dedicated to this source.</FormGroup.Help>
          )}
        </FormGroup>
      )}
      <FormGroup state={errors.preparation_profile ? 'error' : 'default'}>
        <Label htmlFor="document-source-profile">Document preparation</Label>
        <Select
          id="document-source-profile"
          items={[...PREPARATION_PROFILES]}
          value={
            value.fields.preparation_profile
              ? (configuredPreparationProfile(value.fields.preparation_profile)?.value ?? '')
              : 'default'
          }
          onValueChange={(preparation_profile: string) =>
            onChange({ ...value, fields: { ...value.fields, preparation_profile } })
          }
        />
        {errors.preparation_profile && (
          <FormGroup.Error>{errors.preparation_profile}</FormGroup.Error>
        )}
        <FormGroup.Help>
          <DocumentPreparationHelp />
          {value.fields.preparation_profile === LEGACY_GPU_PREPARATION &&
            ' The old GPU setting maps to Docling on CPU. Saving updates the setting.'}
        </FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor="document-source-schedule">Refresh schedule</Label>
        <Select
          id="document-source-schedule"
          items={DOCUMENT_SCHEDULES}
          value={value.fields.schedule || 'manual'}
          onValueChange={(schedule: string) =>
            onChange({ ...value, fields: { ...value.fields, schedule } })
          }
        />
        <FormGroup.Help>
          Each refresh checks access and updates documents for readers with saved credentials. If
          access expires between refreshes, documents stay hidden until the next successful check.
        </FormGroup.Help>
      </FormGroup>
    </>
  )
}

function documentScopeFacts(kind: DocumentSourceType, config: Record<string, unknown>): Fact[] {
  return DOCUMENT_FIELDS[kind].flatMap((field) => {
    if (isSharePointFolderField(field.key) || field.key === 'download_hosts') return []
    const raw = config[field.key]
    const value = Array.isArray(raw)
      ? raw.filter((item) => typeof item === 'string').join(', ')
      : raw
    return typeof value === 'string' && value ? [{ label: field.label, value }] : []
  })
}

function ConfluenceDownloadHosts({
  sourceId,
  saved,
  client,
}: {
  sourceId: string
  saved: string
  client: AdminDataSourcesClient
}) {
  const [editing, setEditing] = useState(false)
  return (
    <>
      {saved || 'None configured'} ·{' '}
      <ButtonInline onClick={() => setEditing(true)}>Edit hosts</ButtonInline>
      {editing && (
        <ConfluenceDownloadHostsDialog
          client={client}
          sourceId={sourceId}
          saved={saved}
          onClose={() => setEditing(false)}
        />
      )}
    </>
  )
}

function ConfluenceDownloadHostsDialog({
  client,
  sourceId,
  saved,
  onClose,
}: {
  client: AdminDataSourcesClient
  sourceId: string
  saved: string
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const [initial] = useState(saved)
  const [value, setValue] = useState(initial)
  const [validate, setValidate] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const hosts = parseConfluenceDownloadHosts(value)
  const previous = parseConfluenceDownloadHosts(initial) ?? []
  const unchanged =
    hosts?.length === previous.length && hosts.every((host) => previous.includes(host))
  const fieldId = 'edit-confluence-download-hosts'
  const formId = 'confluence-download-hosts-form'

  async function save() {
    if (busy || unchanged) return
    setValidate(true)
    setError('')
    if (!hosts) return
    setBusy(true)
    const queryKey = ['admin-source-connection', sourceId]
    try {
      const current = await client.connection(sourceId)
      const config = configOf(current)
      if (confluenceDownloadHostsText(config.download_hosts) !== initial) {
        queryClient.setQueryData(queryKey, current)
        setError('The saved hosts changed. Close this dialog and reopen it to review them.')
        return
      }
      const updated = await client.updateConnection(sourceId, {
        config: updateConfluenceDownloadHosts(config, hosts),
      })
      queryClient.setQueryData(queryKey, updated)
      void queryClient.invalidateQueries({ queryKey: ['document-reader-roster', sourceId] })
      void queryClient.invalidateQueries({ queryKey: ['document-reader', sourceId] })
      toast.success(
        'Hosts saved. In Reader access, re-enter each reader’s credential and verify their access.',
      )
      onClose()
    } catch (err) {
      setError(humanError(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <DialogShell
      open
      title="Edit attachment download hosts"
      body="Clear the field to remove all hosts. Changing the list resets access for existing readers. In Reader access, re-enter each reader’s credential and verify their access to make their documents visible again."
      initialFocusId={fieldId}
      dirty={!unchanged}
      onDismiss={() => {
        if (!busy) onClose()
      }}
      error={error || undefined}
      actions={
        <>
          <Button type="button" variant="invisible" disabled={busy} onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="submit"
            form={formId}
            disabled={busy || unchanged}
            disabledReason={unchanged && !busy ? 'Change the host list before saving.' : undefined}
          >
            {busy ? 'Saving…' : 'Save hosts and reset reader access'}
          </Button>
        </>
      }
    >
      <form
        id={formId}
        aria-busy={busy || undefined}
        onSubmit={(event) => {
          event.preventDefault()
          void save()
        }}
      >
        <DocumentSourceTextField
          id={fieldId}
          field={CONFLUENCE_DOWNLOAD_HOSTS}
          value={value}
          onChange={setValue}
          error={validate && !hosts ? DOWNLOAD_HOSTS_ERROR : undefined}
          readOnly={busy}
        />
      </form>
    </DialogShell>
  )
}

export function DocumentScopeSummary({
  kind,
  sourceId,
  config,
  client,
}: {
  kind: DocumentSourceType
  sourceId: string
  config: Record<string, unknown>
  client: AdminDataSourcesClient
}) {
  const options = useQuery({
    queryKey: ['admin-data-sources', 'document-destinations'],
    queryFn: client.documentDestinations,
  })
  const collection = options.data?.find((item) => item.id === config.collection_id)
  const sharePoint = kind === 'sharepoint_documents'
  const connectionId =
    typeof config.sharepoint_connection_id === 'string' ? config.sharepoint_connection_id : ''
  const { connections, scopes, folders } = useSharePointFolders(client, connectionId, sharePoint)
  const sharePointConnection = connections.data?.find((row) => row.id === connectionId)
  const savedScopeId = typeof config.source_scope_id === 'string' ? config.source_scope_id : ''
  const folder = folders.find((item) => item.value === savedScopeId)
  const parentScopes = configOf(sharePointConnection).scopes
  const savedScopes = Array.isArray(parentScopes)
    ? parentScopes.filter(
        (scope: unknown): scope is { source_scope_id: string; display_path?: unknown } =>
          !!scope &&
          typeof scope === 'object' &&
          'source_scope_id' in scope &&
          scope.source_scope_id === savedScopeId,
      )
    : []
  const savedPath = savedScopes.length === 1 ? savedScopes[0]?.display_path : undefined
  const savedFolder = typeof savedPath === 'string' && savedPath ? savedPath : savedScopeId
  const folderChanged = scopes.isSuccess && !folder
  const loadingScope =
    sharePoint && (connections.isPending || (!!sharePointConnection && scopes.isPending))
  const sharePointFacts =
    sharePoint && !loadingScope
      ? [
          {
            label: 'SharePoint connection',
            value:
              sharePointConnection?.name ?? (connections.isError ? 'Load failed' : 'Unavailable'),
          },
          {
            label: 'Confirmed folder',
            value:
              folder?.label ?? (savedFolder || (scopes.isError ? 'Load failed' : 'Unavailable')),
          },
        ]
      : []
  return (
    <>
      {loadingScope && <StateView state="loading" message="Loading the SharePoint folder…" />}
      <FactList
        label="Source settings"
        layout="properties"
        facts={[
          ...sharePointFacts,
          ...documentScopeFacts(kind, config),
          ...(kind === 'confluence'
            ? [
                {
                  label: CONFLUENCE_DOWNLOAD_HOSTS.label,
                  value: (
                    <ConfluenceDownloadHosts
                      key={sourceId}
                      sourceId={sourceId}
                      saved={confluenceDownloadHostsText(config.download_hosts)}
                      client={client}
                    />
                  ),
                },
              ]
            : []),
          {
            label: 'Document preparation',
            value:
              config.preparation_profile === LEGACY_GPU_PREPARATION
                ? 'Docling on CPU (saved GPU setting)'
                : preparationProfile(config.preparation_profile).label,
          },
          {
            label: 'Refresh schedule',
            value:
              DOCUMENT_SCHEDULES.find((option) => option.value === config.schedule)?.label ??
              (typeof config.schedule === 'string' && config.schedule
                ? config.schedule
                : 'Manually'),
          },
          {
            label: 'Destination collection',
            value: collection ? (
              <ResourceChip kind="collection" name={collection.name} />
            ) : options.isPending ? (
              'Loading…'
            ) : (
              'Unavailable'
            ),
          },
        ]}
      />
      {sharePoint && (connections.isError || scopes.isError) ? (
        <Note
          tone="warn"
          action={{
            label: 'Try again',
            onClick: () => {
              void connections.refetch()
              if (connectionId) void scopes.refetch()
            },
          }}
        >
          Could not load the SharePoint connection and folder.
        </Note>
      ) : sharePoint && (folderChanged || (connections.isSuccess && !sharePointConnection)) ? (
        <Note tone="warn">
          This SharePoint folder is unavailable for reader access. Check that the original
          connection still confirms it, its settings allow reader access and its original collection
          is active.
        </Note>
      ) : null}
      {options.isError && (
        <Note tone="warn" action={{ label: 'Try again', onClick: () => void options.refetch() }}>
          Could not load the collection name.
        </Note>
      )}
    </>
  )
}
