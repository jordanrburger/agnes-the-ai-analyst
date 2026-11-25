import { Combobox, FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import type { AdminDataSourcesClient } from './api'
import {
  AppLink,
  FactList,
  matchesAllTerms,
  Note,
  ResourceChip,
  StateView,
  type Fact,
} from '../../patterns'
import {
  DOCUMENT_FIELDS,
  DOCUMENT_SCHEDULES,
  LEGACY_GPU_PREPARATION,
  PREPARATION_PROFILES,
  configuredPreparationProfile,
  isSharePointFolderField,
  preparationProfile,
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
  collectionId?: string | null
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
    queryKey: ['admin-data-sources', 'sp-scopes', connectionId],
    queryFn: () => client.spScopes(connectionId),
    enabled:
      enabled && connections.isSuccess && connections.data.some((row) => row.id === connectionId),
  })
  const folders: SharePointFolderOption[] = (scopes.data?.items ?? []).flatMap((scope) =>
    scope.document_reader_eligible === true && scope.source_scope_id
      ? [
          {
            value: scope.source_scope_id,
            label: scope.display_path || scope.source_scope_id,
            collectionId: scope.collection_id,
          },
        ]
      : [],
  )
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
            This connection has no confirmed folders eligible for reader access. Choose another
            connection or{' '}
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
          <FormGroup key={field.key} state={errors[field.key] ? 'error' : 'default'}>
            <Label htmlFor={`document-source-${field.key}`}>
              {field.label}
              {field.optional ? ' (optional)' : ''}
            </Label>
            <TextInput
              id={`document-source-${field.key}`}
              required={!field.optional}
              spellCheck={false}
              autoComplete="off"
              value={value.fields[field.key] ?? ''}
              onValueChange={(next) =>
                onChange({ ...value, fields: { ...value.fields, [field.key]: next } })
              }
            />
            {errors[field.key] && <FormGroup.Error>{errors[field.key]}</FormGroup.Error>}
            {field.hint && <FormGroup.Help>{field.hint}</FormGroup.Help>}
          </FormGroup>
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
        <FormGroup state={!sharePoint && errors.collection_id ? 'error' : 'default'}>
          {!sharePoint && (
            <>
              <Label htmlFor="document-source-collection">Destination collection</Label>
              <Select
                id="document-source-collection"
                placeholder="Choose a collection"
                items={destinations}
                value={value.collection_id}
                onValueChange={(collection_id: string) => onChange({ ...value, collection_id })}
              />
              {errors.collection_id && <FormGroup.Error>{errors.collection_id}</FormGroup.Error>}
            </>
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
    if (isSharePointFolderField(field.key)) return []
    const raw = config[field.key]
    const value = Array.isArray(raw)
      ? raw.filter((item) => typeof item === 'string').join(', ')
      : raw
    return typeof value === 'string' && value ? [{ label: field.label, value }] : []
  })
}

export function DocumentScopeSummary({
  kind,
  config,
  client,
}: {
  kind: DocumentSourceType
  config: Record<string, unknown>
  client: AdminDataSourcesClient
}) {
  const options = useQuery({
    queryKey: ['admin-data-sources', 'document-destinations'],
    queryFn: client.documentDestinations,
  })
  const collection = options.data?.find((item) => item.value === config.collection_id)
  const sharePoint = kind === 'sharepoint_documents'
  const connectionId =
    typeof config.sharepoint_connection_id === 'string' ? config.sharepoint_connection_id : ''
  const { connections, scopes, folders } = useSharePointFolders(client, connectionId, sharePoint)
  const sharePointConnection = connections.data?.find((row) => row.id === connectionId)
  const folder = scopes.data?.items.find(
    (scope) => scope.source_scope_id === config.source_scope_id,
  )
  const folderChanged =
    scopes.isSuccess && !folders.some((item) => item.value === config.source_scope_id)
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
            value: folder?.display_path ?? (scopes.isError ? 'Load failed' : 'Unavailable'),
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
              <ResourceChip kind="collection" name={collection.label} />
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
          This SharePoint folder is unavailable for reader access. Check the original SharePoint
          connection and its confirmed scope.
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
