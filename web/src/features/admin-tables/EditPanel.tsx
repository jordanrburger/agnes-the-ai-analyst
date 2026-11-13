import { WhereFiltersEditor } from './WhereFiltersEditor'
import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import {
  ConfirmAction,
  KindTile,
  ListRow,
  Note,
  SidePanel,
  SidePanelSection,
  StateView,
} from '../../patterns'
import {
  useFormSections,
  type FieldSuggest,
  type FormField,
  type FormSection,
  type FormValues,
} from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'
import { widenRefusal, updateErrorText, type EditClient, type EditPayload } from './editApi'
import {
  BQ_ACCESS_OPTIONS,
  BQ_SYNC_OPTIONS,
  GENERIC_STRATEGY_OPTIONS,
  GRANULARITY_OPTIONS,
  KB_MODES,
  KB_REFRESH_OPTIONS,
  KB_STRATEGY_OPTIONS,
  bqEnforcementEffective,
  bqEnforcementInherit,
  bqModeWarning,
  bqSourceRef,
  bqSqlStub,
  editInitialValues,
  editKind,
  editPayload,
  kbCurrentMode,
  kbRefreshHint,
  RETIRED_NOTE_MAX,
  isRetired,
  retireInitialValues,
  retirePayload,
  type EditKind,
} from './editForm'
import { errorText } from './register'
import type { SourceConnection } from './registerApi'
import type { RegistryRow } from './types'
import { pluralWord, pluralize } from '../../patterns/pluralize'

export interface EditPanelProps {
  row: RegistryRow
  client: EditClient
  onClose: () => void
  onAddToPackage: () => void
}

const SCHEDULE_HELP =
  'How often Agnes refreshes the local copy. every 15m, every 6h, daily 03:00, cron 0 5 7 * * (UTC).'
const SERVER_ONLY_HELP =
  'Keep the parquet server-side and queryable via agnes query --remote, but skip it in agnes pull. Only applies to synced tables; cleared automatically when switching to Live.'
const FILTER_HELP =
  'Server-side row filter run by the Keboola Storage API export, as a JSON spec. Leave empty for a full-table export. Keys: where_filters, columns, changed_since, changed_until, limit, file_type. Operators: eq, ne, gt, ge, lt, le. Date placeholders ({{today}}, {{last_3_months}}) are resolved at sync time. SQL is not accepted: use Direct extract for DuckDB-SQL pulls.'

const val = (values: FormValues, key: string) => String(values[key] ?? '')

function idFields(row: RegistryRow): FormField[] {
  return [
    {
      kind: 'readonly',
      name: 'id',
      label: 'Table ID',
      value: row.id,
      help: 'Slugified id, immutable.',
    },
    {
      kind: 'readonly',
      name: 'source_type',
      label: 'Source type',
      value: row.source_type ?? '—',
    },
  ]
}

function datasetSuggest(client: EditClient): FieldSuggest {
  return {
    label: 'Discover',
    busyLabel: 'Discovering…',
    load: async () => (await client.bigqueryDatasets()).map((value) => ({ value })),
    loaded: (count) => `Loaded ${pluralize(count, 'dataset')} from the configured BigQuery project`,
    empty: () => 'The configured BigQuery project has no datasets. Type the dataset name instead.',
  }
}

function tableSuggest(client: EditClient): FieldSuggest {
  return {
    label: 'List tables',
    busyLabel: 'Listing…',
    unavailable: (v) => (val(v, 'dataset').trim() ? null : 'Fill in the dataset first.'),
    load: async (v) =>
      (await client.bigqueryTables(val(v, 'dataset').trim())).map((t) => ({
        value: t.name,
        label: t.tableType ? `${t.name} (${t.tableType})` : t.name,
      })),
    loaded: (count) => `Loaded ${pluralize(count, 'table')} from the configured BigQuery project`,
    empty: (v) =>
      `No tables or views in ${val(v, 'dataset').trim()} in the configured BigQuery project. Check the dataset name, or type the table name.`,
    dependsOn: ['dataset'],
  }
}

function bqFields(
  row: RegistryRow,
  client: EditClient,
  onBase: () => Promise<string | null>,
): FormField[] {
  const synced = (v: FormValues) => val(v, 'access') === 'synced'
  const customSql = (v: FormValues) => synced(v) && val(v, 'sync') === 'custom'
  return [
    ...idFields(row),
    {
      kind: 'select',
      name: 'access',
      label: 'How should analysts access this data?',
      options: BQ_ACCESS_OPTIONS,
      help: (v) => bqModeWarning(row, val(v, 'access')),
    },
    {
      kind: 'select',
      name: 'enforcement',
      label: 'Enforcement',
      options: [
        { value: 'inherit', label: bqEnforcementInherit(row) },
        { value: 'service', label: 'Service' },
        { value: 'passthrough', label: 'Passthrough' },
      ],
      help: (v) =>
        bqEnforcementEffective(row, val(v, 'enforcement')) ??
        "Who BigQuery reads this table as. Inherit follows the table's BigQuery connection. Service reads as the service account for everyone. Passthrough reads as the person asking, with their own BigQuery permissions, and allows no synced copy. A query that mixes service and passthrough tables is refused.",
    },
    {
      kind: 'select',
      name: 'sync',
      label: 'What to sync?',
      options: BQ_SYNC_OPTIONS,
      visibleWhen: synced,
    },
    {
      kind: 'text',
      name: 'dataset',
      label: 'Dataset',
      placeholder: 'e.g. analytics',
      suggest: datasetSuggest(client),
      visibleWhen: (v) => !customSql(v),
    },
    {
      kind: 'text',
      name: 'project',
      label: 'Project (optional)',
      placeholder: 'defaults to the configured data project',
      help: 'Live access only. Leave blank unless the table lives in a different GCP project than the one configured in Instance settings. Filling it in sets an explicit project.dataset.table path; clearing it reverts to the configured project.',
      visibleWhen: (v) => !synced(v),
    },
    {
      kind: 'text',
      name: 'source_table',
      label: 'Source table / view',
      placeholder: 'e.g. orders',
      suggest: tableSuggest(client),
      help: 'Table or view name within the dataset. Live access reads a base table through the Storage Read API and a view through the BigQuery jobs API (cost-guarded). Synced access handles both: the scheduler runs SELECT * and writes a parquet.',
      visibleWhen: (v) => !customSql(v),
    },
    {
      kind: 'multiline',
      name: 'source_query',
      label: 'SQL',
      minRows: 8,
      help: 'SELECT statement, no trailing semicolon. Native BigQuery identifiers are recommended so the cost guardrail engages.',
      action: { label: 'Use table as base', run: onBase },
      visibleWhen: customSql,
    },
    {
      kind: 'text',
      name: 'sync_schedule',
      label: 'Sync schedule (optional)',
      placeholder: 'every 6h',
      help: SCHEDULE_HELP,
      visibleWhen: synced,
    },
    {
      kind: 'toggle',
      name: 'server_only',
      label: "Server-only (don't distribute to laptops)",
      help: SERVER_ONLY_HELP,
      visibleWhen: synced,
    },
    {
      kind: 'multiline',
      name: 'description',
      label: 'Description (optional)',
      placeholder: 'Brief description of the table contents...',
    },
  ]
}

function connectionOptions(row: RegistryRow, connections: SourceConnection[]) {
  const options = [
    { value: '', label: 'Default Keboola connection' },
    ...connections.map((c) => ({ value: c.id, label: c.name })),
  ]
  if (row.connection_id && !options.some((o) => o.value === row.connection_id)) {
    options.push({ value: row.connection_id, label: row.connection_id })
  }
  return options
}

function kbFields(
  row: RegistryRow,
  connections: SourceConnection[],
  connectionEditEnabled: boolean,
): FormField[] {
  const mode = (v: FormValues) => val(v, 'mode')
  const synced = (v: FormValues) => mode(v) !== 'remote'
  const direct = (v: FormValues) => mode(v) === 'direct'
  const strategy = (v: FormValues) => val(v, 'strategy')
  return [
    ...idFields(row),
    ...(connectionEditEnabled && (connections.length > 0 || row.connection_id)
      ? [
          {
            kind: 'select' as const,
            name: 'connection_id',
            label: 'Source connection',
            options: connectionOptions(row, connections),
            help: 'Which Keboola project this table is read from. Changing it moves the table to that project on the next sync.',
          },
        ]
      : []),
    {
      kind: 'select',
      name: 'mode',
      label: 'How should analysts access this data?',
      options: KB_MODES.map((m) => ({
        value: m.value,
        label: m.label,
        hint: `${m.hint} → query_mode: ${m.queryMode}`,
      })),
      help: kbCurrentMode(row),
    },
    {
      kind: 'text',
      name: 'bucket',
      label: 'Bucket',
      placeholder: 'e.g. in.c-sales',
    },
    {
      kind: 'text',
      name: 'source_table',
      label: 'Source table',
      placeholder: 'e.g. orders',
    },
    {
      kind: 'multiline',
      name: 'filter',
      label: 'Storage API filter (optional)',
      minRows: 6,
      placeholder:
        '{"where_filters": [{"column": "date", "operator": "ge", "values": ["{{last_3_months}}"]}]}',
      help: FILTER_HELP,
      visibleWhen: (v) => mode(v) === 'custom',
    },
    {
      kind: 'select',
      name: 'refresh',
      label: 'Refresh',
      options: KB_REFRESH_OPTIONS,
      help: (v) => kbRefreshHint(val(v, 'refresh')),
      visibleWhen: synced,
    },
    {
      kind: 'text',
      name: 'schedule',
      label: 'Schedule',
      placeholder: 'every 6h',
      help: 'e.g. every 6h, daily 03:00, cron 0 */4 * * *.',
      visibleWhen: (v) => synced(v) && val(v, 'refresh') === 'scheduled',
    },
    {
      kind: 'multiline',
      name: 'description',
      label: 'Description (optional)',
    },
    {
      kind: 'text',
      name: 'primary_key',
      label: 'Primary key',
      placeholder: 'e.g. id',
      help: 'Comma-separated list. Required for Direct extract → Incremental.',
    },
    {
      kind: 'toggle',
      name: 'server_only',
      label: "Server-only (don't distribute to laptops)",
      help: 'Keep the parquet server-side and queryable via agnes query --remote, but skip it in agnes pull. Only applies to synced (local / materialized) tables.',
      visibleWhen: synced,
    },
    {
      kind: 'select',
      name: 'strategy',
      label: 'Sync strategy',
      options: KB_STRATEGY_OPTIONS,
      visibleWhen: direct,
    },
    {
      kind: 'text',
      name: 'window_days',
      label: 'Incremental window (days, default 7)',
      placeholder: '7',
      visibleWhen: (v) => direct(v) && ['incremental', 'partitioned'].includes(strategy(v)),
    },
    {
      kind: 'text',
      name: 'max_history_days',
      label: 'Max history (days, first sync only)',
      placeholder: '365',
      visibleWhen: (v) => direct(v) && ['incremental', 'partitioned'].includes(strategy(v)),
    },
    {
      kind: 'text',
      name: 'partition_by',
      label: 'Partition by column (required)',
      placeholder: 'e.g. event_date',
      visibleWhen: (v) => direct(v) && strategy(v) === 'partitioned',
    },
    {
      kind: 'select',
      name: 'granularity',
      label: 'Granularity',
      options: GRANULARITY_OPTIONS,
      visibleWhen: (v) => direct(v) && strategy(v) === 'partitioned',
    },
    {
      kind: 'text',
      name: 'chunk_days',
      label: 'Initial-load chunk size (days, default 30)',
      placeholder: '30',
      visibleWhen: (v) => direct(v) && strategy(v) === 'partitioned',
    },
    {
      kind: 'custom',
      name: 'where_filters',
      label: 'Where filters (optional)',
      help: 'Filters the export applies; the rows are saved as JSON. Operators: eq, ne, gt, ge, lt, le. Date placeholders ({{today}}, {{last_3_months}}) are resolved at sync time. Not compatible with Incremental.',
      visibleWhen: (v) => direct(v) && strategy(v) !== 'incremental',
      render: (field) => (
        <WhereFiltersEditor
          label={field.label}
          value={field.value}
          onChange={field.onChange}
          help={typeof field.help === 'string' ? field.help : undefined}
          placeholder='[{"column": "date", "operator": "ge", "values": ["{{last_3_months}}"]}]'
        />
      ),
    },
  ]
}

function genericFields(row: RegistryRow): FormField[] {
  return [
    ...idFields(row),
    {
      kind: 'select',
      name: 'sync_strategy',
      label: 'Sync strategy',
      options: GENERIC_STRATEGY_OPTIONS,
    },
    { kind: 'text', name: 'primary_key', label: 'Primary key', placeholder: 'e.g. id' },
    { kind: 'multiline', name: 'description', label: 'Description (optional)' },
  ]
}

const SUBTITLE: Record<EditKind, string> = {
  bigquery: 'Edit BigQuery table',
  keboola: 'Edit Keboola table',
  generic: 'Edit table',
}

interface PendingWiden {
  payload: EditPayload
  tables: string[]
}

export function EditPanel({ row, client, onClose, onAddToPackage }: EditPanelProps) {
  const queryClient = useQueryClient()
  const forms = useFormSections()
  const kind = editKind(row)
  const name = row.display_name || row.name
  const [saved, setSaved] = useState(false)
  const [pending, setPending] = useState<PendingWiden | null>(null)
  const [leaving, setLeaving] = useState<{ id: string; name: string } | null>(null)
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['admin-tables'] })

  const context = useQuery({
    queryKey: ['admin-tables', 'edit-context', row.id],
    queryFn: () => client.context(row.id),
  })

  const connections = useQuery({
    queryKey: ['admin-tables', 'edit-connections', 'keboola'],
    queryFn: () => client.connections('keboola'),
    enabled: kind === 'keboola' && context.data?.connectionEditEnabled === true,
  })

  const widen = useMutation({
    mutationFn: (payload: EditPayload) => client.update(row.id, payload, true),
    onSuccess: () => {
      toast.success('Table updated')
      void refresh()
      onClose()
    },
    onError: (error) => {
      setPending(null)
      toast.error(`Could not widen BigQuery access: ${updateErrorText(error)} Try again.`)
    },
  })

  const remove = useMutation({
    mutationFn: (pkgId: string) => client.removeFromPackage(pkgId, row.id),
    onSuccess: () => {
      setLeaving(null)
      toast.success('Removed from the data package')
      void context.refetch()
      void refresh()
    },
    onError: (error) =>
      toast.error(`Could not remove the table from the package: ${errorText(error)} Try again.`),
  })

  const useAsBase = async () => {
    const ref = bqSourceRef(row)
    if (!ref) {
      toast(
        'Fill in the dataset and source table on Live first, or write the SQL by hand.',
        'warning',
      )
      return null
    }
    return bqSqlStub(ref)
  }

  const persist = async (payload: EditPayload, done: string) => {
    try {
      await client.update(row.id, payload)
    } catch (error) {
      const refusal = widenRefusal(error)
      if (refusal) {
        setPending({ payload, tables: refusal.tables })
        throw new Error('Confirm widening BigQuery access to save this change.', { cause: error })
      }
      throw new Error(updateErrorText(error), { cause: error })
    }
    toast.success(done)
    void refresh()
    setSaved(true)
  }

  const save = (values: FormValues) => persist(editPayload(row, values), 'Table updated')

  useEffect(() => {
    if (saved && !forms.dirty) onClose()
  }, [saved, forms.dirty, onClose])

  const saveRetirement = (values: FormValues) =>
    persist(retirePayload(values), isRetired(values) ? 'Table retired' : 'Table no longer retired')
  const retireSection: FormSection = {
    id: 'retire',
    title: 'Retirement',
    intro:
      'A retired table answers every read with "retired", naming the table that replaces it to anyone who can read that one. Everyone who asks for it sees your note, so keep it free of anything sensitive. Admins keep reading it.',
    fields: [
      { kind: 'toggle', name: 'retired', label: 'Retired' },
      {
        kind: 'text',
        name: 'replaced_by',
        label: 'Replaced by (optional)',
        placeholder: 'Table id',
        visibleWhen: isRetired,
      },
      {
        kind: 'multiline',
        name: 'retired_note',
        label: 'Note (optional)',
        maxLength: RETIRED_NOTE_MAX,
        visibleWhen: isRetired,
      },
    ],
    values: retireInitialValues(row),
    submitLabel: 'Save retirement',
    disableSubmitUntilDirty: true,
    onSubmit: saveRetirement,
  }

  const section: FormSection = {
    id: 'edit',
    title: SUBTITLE[kind],
    fields:
      kind === 'bigquery'
        ? bqFields(row, client, useAsBase)
        : kind === 'keboola'
          ? kbFields(row, connections.data ?? [], context.data?.connectionEditEnabled === true)
          : genericFields(row),
    values: editInitialValues(row),
    submitLabel: 'Save changes',
    disableSubmitUntilDirty: true,
    test:
      kind === 'keboola'
        ? {
            label: 'Test connection',
            run: (values) =>
              client.testKeboola(String(values.connection_id ?? row.connection_id ?? '') || null),
          }
        : undefined,
    onSubmit: save,
  }

  const keboolaDisconnected =
    kind === 'keboola' &&
    context.data !== undefined &&
    !context.data.connectedSources.includes('keboola')
  const packages = context.data?.packages ?? []
  const connectionsLoading = connections.isPending && connections.fetchStatus !== 'idle'
  const formReady = kind !== 'keboola' || (!context.isPending && !connectionsLoading)

  return (
    <>
      <SidePanel
        open
        onOpenChange={(open) => {
          if (!open) onClose()
        }}
        title={name}
        subtitle={SUBTITLE[kind]}
        lead={<KindTile kind="table" size={40} />}
        size="wide"
        lockEscape={pending !== null || forms.dirty}
      >
        {keboolaDisconnected ? (
          <Note
            tone="warn"
            action={{ label: 'Open data sources', href: '/admin/data-sources?add=1' }}
          >
            Keboola is not connected, so Test connection will fail.
          </Note>
        ) : null}
        {connections.isError ? (
          <Note
            tone="warn"
            heading="Couldn't load the source connections"
            action={{ label: 'Try again', onClick: () => void connections.refetch() }}
          >
            Other changes can still be saved; the table's connection can't be changed until the
            list loads.
          </Note>
        ) : null}
        {formReady ? (
          forms.body(section, row.id)
        ) : (
          <StateView state="loading" message="Loading table…" />
        )}
        {context.data?.retirementEnabled && row.source_type !== 'internal'
          ? forms.body(retireSection, row.id)
          : null}
        {forms.guard}
        <SidePanelSection
          title="Data packages"
          description="Bundle this table into one or more data packages so analysts can opt in to it as a group."
          end={
            <Button type="button" variant="secondary" onClick={onAddToPackage}>
              Add to a data package…
            </Button>
          }
        >
          {context.isPending ? (
            <StateView state="loading" message="Loading data packages…" />
          ) : null}
          {context.isError ? (
            <StateView
              state="failed"
              message={`Could not load the data packages: ${errorText(context.error)}`}
            />
          ) : null}
          {context.isSuccess && packages.length === 0 ? (
            <StateView state="empty" message="This table is in no data package." />
          ) : null}
          {packages.map((pkg) => (
            <ListRow
              key={pkg.id}
              href={`/admin/data-packages/${encodeURIComponent(pkg.id)}`}
              title={pkg.name}
              action={
                <Button
                  type="button"
                  variant="danger"
                  disabled={remove.isPending}
                  onClick={() => setLeaving({ id: pkg.id, name: pkg.name })}
                >
                  Remove…
                </Button>
              }
            />
          ))}
        </SidePanelSection>
      </SidePanel>
      <ConfirmAction
        open={pending !== null}
        title="Widen BigQuery access?"
        body={
          pending
            ? `${pending.tables.length} BigQuery ${pluralWord(pending.tables.length, 'table')} would stop reading as each person and read with the connection's service identity instead. People may then see rows and columns BigQuery denies them.${pending.tables.length > 0 ? ` Tables: ${pending.tables.join(', ')}.` : ''}`
            : undefined
        }
        confirmLabel="Yes, widen access"
        busyLabel="Saving…"
        busy={widen.isPending}
        onCancel={() => setPending(null)}
        onConfirm={() => {
          if (pending) widen.mutate(pending.payload)
        }}
      />
      <ConfirmAction
        open={leaving !== null}
        title={leaving ? `Remove ${name} from ${leaving.name}?` : ''}
        body={`People who reach ${name} only through ${leaving?.name ?? 'this package'} lose access to it. Adding it back restores their access.`}
        confirmLabel="Remove from package"
        busyLabel="Removing…"
        busy={remove.isPending}
        onCancel={() => setLeaving(null)}
        onConfirm={() => {
          if (leaving) remove.mutate(leaving.id)
        }}
      />
    </>
  )
}
