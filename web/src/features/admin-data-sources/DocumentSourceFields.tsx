import { FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import type { AdminDataSourcesClient } from './api'
import { FactList, ResourceChip, Note, StateView, type Fact } from '../../patterns'
import {
  DOCUMENT_FIELDS,
  DOCUMENT_SCHEDULES,
  PREPARATION_PROFILES,
  preparationProfile,
  type DocumentDraft,
  type DocumentSourceType,
} from './documentSources'

interface CollectionOption {
  value: string
  label: string
}

export function DocumentSourceFields({
  kind,
  value,
  onChange,
  collections,
  loading,
  failed,
  errors,
  retry,
}: {
  kind: DocumentSourceType
  value: DocumentDraft
  onChange: (draft: DocumentDraft) => void
  collections: CollectionOption[]
  loading: boolean
  retry: () => void
  errors: Record<string, string>
  failed: boolean
}) {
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
      {DOCUMENT_FIELDS[kind].map((field) => (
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
      <FormGroup state={errors.collection_id ? 'error' : 'default'}>
        <Label htmlFor="document-source-collection">Destination collection</Label>
        <Select
          id="document-source-collection"
          placeholder="Choose a collection"
          items={collections}
          value={value.collection_id}
          onValueChange={(collection_id: string) => onChange({ ...value, collection_id })}
        />
        {errors.collection_id && <FormGroup.Error>{errors.collection_id}</FormGroup.Error>}
        {loading ? (
          <StateView state="loading" message="Loading collections…" />
        ) : failed ? (
          <Note tone="warn" action={{ label: 'Try again', onClick: retry }}>
            Could not load collections.
          </Note>
        ) : collections.length === 0 ? (
          <Note tone="neutral" action={{ label: 'Reload collections', onClick: retry }}>
            Ask your administrator to create a dedicated collection, then reload the list.
          </Note>
        ) : (
          <FormGroup.Help>Choose an empty collection dedicated to this source.</FormGroup.Help>
        )}
      </FormGroup>
      <FormGroup>
        <Label htmlFor="document-source-profile">Document preparation</Label>
        <Select
          id="document-source-profile"
          items={[...PREPARATION_PROFILES]}
          value={value.fields.preparation_profile || 'default'}
          onValueChange={(preparation_profile: string) =>
            onChange({ ...value, fields: { ...value.fields, preparation_profile } })
          }
        />
        <FormGroup.Help>
          Docling reads PDF layout on the instance. GPU processing requires a configured CUDA
          worker.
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
  return (
    <>
      <FactList
        label="Source settings"
        layout="properties"
        facts={[
          ...documentScopeFacts(kind, config),
          {
            label: 'Document preparation',
            value: preparationProfile(config.preparation_profile).label,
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
      {options.isError && (
        <Note tone="warn" action={{ label: 'Try again', onClick: () => void options.refetch() }}>
          Could not load the collection name.
        </Note>
      )}
    </>
  )
}
