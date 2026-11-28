import {
  Button,
  Checkbox,
  FormGroup,
  Label,
  RadioGroup,
  Select,
  Textarea,
  TextInput,
} from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { ChoiceList, LoadFailed, Note, PanelSteps, StateView } from '../../patterns'
import { TreePicker, type TreeNode, type TreePick } from '../../patterns/TreePicker'
import {
  emptyForm,
  modeShape,
  REFRESH_HINTS,
  SOURCES,
  splitManual,
  validateRegister,
  type Enforcement,
  type Granularity,
  type PickedTable,
  type RefreshMode,
  type RegisterForm,
  type RegisterMode,
  type RegisterSource,
  type SyncStrategy,
} from './register'
import { WhereFiltersEditor } from './WhereFiltersEditor'
import type { RegisterClient } from './registerApi'
import { formatNumber } from '../../patterns/numberFormat'

export { registryName } from './register'
export type { PickedTable, RegisterForm, RegisterSource } from './register'

export interface RegisterPanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  source: RegisterSource
  client: RegisterClient
  busy: boolean
  onSubmit: (form: RegisterForm) => void
}

const KEY = ['admin-tables', 'register'] as const

const STRATEGIES = [
  { value: 'full_refresh', label: 'Full refresh: pull the entire table each tick' },
  { value: 'incremental', label: 'Incremental: pull rows changed since the last sync' },
  { value: 'partitioned', label: 'Partitioned: per-partition files by month, day or year' },
]

const GRANULARITIES = [
  { value: 'month', label: 'Month (YYYY_MM.parquet)' },
  { value: 'day', label: 'Day (YYYY_MM_DD.parquet)' },
  { value: 'year', label: 'Year (YYYY.parquet)' },
]

const REFRESH = [
  { value: 'on_change', label: 'When the data changes in Keboola' },
  { value: 'scheduled', label: 'On a schedule' },
  { value: 'manual', label: 'Manually only' },
]

function rowsText(rows: number | null | undefined): string | undefined {
  return typeof rows === 'number' ? `${formatNumber(rows)} rows` : undefined
}

function branch(id: string, name: string, count: number): TreeNode {
  return { id: `bucket:${id}`, name, branch: true, selectable: false, meta: `${count} tables` }
}

interface FieldProps {
  id: string
  label: string
  value: string
  onChange: (value: string) => void
  help?: string
  placeholder?: string
}

function TextField({ id, label, value, onChange, help, placeholder }: FieldProps) {
  return (
    <FormGroup>
      <Label htmlFor={id}>{label}</Label>
      <TextInput
        id={id}
        value={value}
        autoComplete="off"
        placeholder={placeholder}
        onValueChange={onChange}
      />
      {help ? <FormGroup.Help>{help}</FormGroup.Help> : null}
    </FormGroup>
  )
}

function AreaField({ id, label, value, onChange, help, placeholder }: FieldProps) {
  return (
    <FormGroup>
      <Label htmlFor={id}>{label}</Label>
      <Textarea id={id} value={value} placeholder={placeholder} onValueChange={onChange} />
      {help ? <FormGroup.Help>{help}</FormGroup.Help> : null}
    </FormGroup>
  )
}

interface ConfigureProps {
  form: RegisterForm
  patch: (change: Partial<RegisterForm>) => void
  inheritLabel: string
}

function ConfigureStep({ form, patch, inheritLabel }: ConfigureProps) {
  const spec = SOURCES[form.source]
  const shape = modeShape(form.source, form.mode, form.strategy)
  const count = form.tables.length
  const keboola = form.source === 'keboola'
  const showSchedule = shape.schedule && (!shape.refresh || form.refresh === 'scheduled')
  return (
    <>
      <p>
        {count === 1
          ? `Registering “${form.tables[0]?.table ?? ''}”.`
          : `These settings apply to all ${count} picked tables.`}
      </p>
      <RadioGroup<RegisterMode>
        variant="radio-block"
        orientation="vertical"
        aria-label="How should analysts access this data?"
        value={form.mode}
        onValueChange={(mode) => patch({ mode })}
      >
        {spec.modes.map((option) => (
          <RadioGroup.Item
            key={option.value}
            value={option.value}
            disabled={option.custom === true && count > 1}
            description={option.description}
          >
            {option.title}
          </RadioGroup.Item>
        ))}
      </RadioGroup>
      {count > 1 && spec.modes.some((m) => m.custom) ? (
        <Note tone="neutral">
          A custom query or filtered export registers one table. Pick a single table to use it.
        </Note>
      ) : null}
      {shape.project ? (
        <TextField
          id="register-project"
          label="Project (optional)"
          value={form.project}
          placeholder="defaults to the configured data project"
          help="Live access only. Leave blank unless the table lives in a different project."
          onChange={(project) => patch({ project })}
        />
      ) : null}
      {shape.enforcement ? (
        <FormGroup>
          <Label>Enforcement</Label>
          <Select
            aria-label="Enforcement"
            items={[
              { value: 'inherit', label: inheritLabel },
              { value: 'service', label: 'Service' },
              { value: 'passthrough', label: 'Passthrough' },
            ]}
            value={form.enforcement}
            onValueChange={(value) => patch({ enforcement: value as Enforcement })}
          />
          <FormGroup.Help>
            Who BigQuery reads these tables as. Inherit follows the BigQuery connection; Service
            reads as the service account; Passthrough reads as the person asking and allows no
            synced copy.
          </FormGroup.Help>
        </FormGroup>
      ) : null}
      {shape.sql ? (
        <AreaField
          id="register-sql"
          label="SQL"
          value={form.customQuery}
          help="SELECT statement, no trailing semicolon. The result is materialized to parquet."
          onChange={(customQuery) => patch({ customQuery })}
        />
      ) : null}
      {shape.strategy ? (
        <>
          <FormGroup>
            <Label>Sync strategy</Label>
            <Select
              aria-label="Sync strategy"
              items={STRATEGIES}
              value={form.strategy}
              onValueChange={(value) => patch({ strategy: value as SyncStrategy })}
            />
          </FormGroup>
          {form.strategy !== 'full_refresh' ? (
            <>
              <TextField
                id="register-window"
                label="Incremental window (days, default 7)"
                value={form.windowDays}
                onChange={(windowDays) => patch({ windowDays })}
              />
              <TextField
                id="register-history"
                label="Max history (days, first sync only)"
                value={form.maxHistoryDays}
                onChange={(maxHistoryDays) => patch({ maxHistoryDays })}
              />
            </>
          ) : null}
          {form.strategy === 'partitioned' ? (
            <>
              <TextField
                id="register-partition"
                label="Partition by column (required)"
                value={form.partitionBy}
                placeholder="event_date"
                onChange={(partitionBy) => patch({ partitionBy })}
              />
              <FormGroup>
                <Label>Granularity</Label>
                <Select
                  aria-label="Granularity"
                  items={GRANULARITIES}
                  value={form.granularity}
                  onValueChange={(value) => patch({ granularity: value as Granularity })}
                />
              </FormGroup>
              <TextField
                id="register-chunk"
                label="Initial-load chunk (days)"
                value={form.chunkDays}
                onChange={(chunkDays) => patch({ chunkDays })}
              />
            </>
          ) : null}
        </>
      ) : null}
      {shape.filter ? (
        <WhereFiltersEditor
          label="Row filter (optional)"
          value={form.whereFilters}
          placeholder='[{"column": "date", "operator": "ge", "values": ["{{last_3_months}}"]}]'
          help="Filters the Storage API export applies; the rows are saved as JSON. Leave empty for a full-table export. Operators: eq, ne, gt, ge, lt, le. Date placeholders: {{today}}, {{last_week}}, {{last_month}}, {{last_2_months}}, {{last_3_months}}, {{last_6_months}}, {{last_year}}, {{last_2_years}}, {{start_of_3_months_ago}}."
          onChange={(whereFilters) => patch({ whereFilters })}
        />
      ) : null}
      {shape.refresh ? (
        <FormGroup>
          <Label>Refresh</Label>
          <Select
            aria-label="Refresh"
            items={REFRESH}
            value={form.refresh}
            onValueChange={(value) => patch({ refresh: value as RefreshMode })}
          />
          <FormGroup.Help>{REFRESH_HINTS[form.refresh]}</FormGroup.Help>
        </FormGroup>
      ) : null}
      {showSchedule ? (
        <TextField
          id="register-schedule"
          label="Sync schedule (default every 1h)"
          value={form.schedule}
          placeholder="every 6h"
          onChange={(schedule) => patch({ schedule })}
        />
      ) : null}
      {shape.serverOnly ? (
        <Checkbox
          checked={form.serverOnly}
          onCheckedChange={(on) => patch({ serverOnly: on === true })}
        >
          Server-only (don’t distribute to laptops)
        </Checkbox>
      ) : null}
      {keboola ? (
        <TextField
          id="register-primary-key"
          label="Primary key (optional)"
          value={form.primaryKey}
          placeholder="id"
          help="Comma-separated. Required for Direct extract with the incremental strategy."
          onChange={(primaryKey) => patch({ primaryKey })}
        />
      ) : null}
      {count === 1 ? (
        <TextField
          id="register-view-name"
          label="View name"
          value={form.viewName}
          placeholder={form.tables[0]?.table}
          help="The name analysts use to query the data. Leave empty to keep the table’s own name."
          onChange={(viewName) => patch({ viewName })}
        />
      ) : null}
      <AreaField
        id="register-description"
        label="Description (optional)"
        value={form.description}
        placeholder="Brief description of the table contents"
        onChange={(description) => patch({ description })}
      />
      <TextField
        id="register-folder"
        label="Folder (optional)"
        value={form.folder}
        placeholder="crm, finance, marketing"
        onChange={(folder) => patch({ folder })}
      />
    </>
  )
}

export function RegisterPanel({
  open,
  onOpenChange,
  source,
  client,
  busy,
  onSubmit,
}: RegisterPanelProps) {
  const queryClient = useQueryClient()
  const spec = SOURCES[source]
  const [form, setForm] = useState<RegisterForm>(() => emptyForm(source))
  const [picked, setPicked] = useState<Map<string, PickedTable>>(new Map())
  const [manual, setManual] = useState('')
  const [manualError, setManualError] = useState<string | null>(null)

  const [wasOpen, setWasOpen] = useState(open)
  if (open !== wasOpen) {
    setWasOpen(open)
    if (open) {
      setForm(emptyForm(source))
      setPicked(new Map())
      setManual('')
      setManualError(null)
    }
  }

  const patch = (change: Partial<RegisterForm>) => setForm((current) => ({ ...current, ...change }))

  const connected = useQuery({
    queryKey: [...KEY, 'connected'],
    queryFn: client.connectedSources,
    enabled: open,
  })
  const keboolaSources = useQuery({
    queryKey: [...KEY, 'keboola-sources'],
    queryFn: client.keboolaSources,
    enabled: open && source === 'keboola',
  })
  const snowflake = useQuery({
    queryKey: [...KEY, 'snowflake-connections'],
    queryFn: () => client.connections('snowflake'),
    enabled: open && source === 'snowflake',
  })
  const bigquery = useQuery({
    queryKey: [...KEY, 'bigquery-connections'],
    queryFn: () => client.connections('bigquery'),
    enabled: open && source === 'bigquery',
  })

  const connections =
    source === 'keboola'
      ? (keboolaSources.data ?? [])
          .filter((s) => !s.derived)
          .map((s) => ({ id: s.id, name: s.name, subtitle: s.subtitle ?? undefined }))
      : (snowflake.data ?? []).map((c) => ({ id: c.id, name: c.name, subtitle: undefined }))
  const defaultConnection =
    source === 'snowflake'
      ? (snowflake.data?.find((c) => c.is_default)?.id ?? connections[0]?.id ?? '')
      : (connections[0]?.id ?? '')
  const chosen = form.connectionId || defaultConnection
  const connectionsQuery = source === 'keboola' ? keboolaSources : snowflake

  const inheritedConnection = bigquery.data?.find((c) => c.is_default)
  const inherited =
    inheritedConnection?.enforcement_mode === 'passthrough' ? 'Passthrough' : 'Service'
  const inheritLabel = bigquery.data ? `Inherit (${inherited})` : 'Inherit from the connection'

  const cached = <T,>(key: readonly unknown[], fetcher: () => Promise<T>) =>
    queryClient.fetchQuery({ queryKey: [...KEY, source, chosen, ...key], queryFn: fetcher })

  const load = async (trail: readonly TreeNode[]): Promise<TreeNode[]> => {
    const bucket = trail[0]
    const bucketId = bucket?.id.replace(/^bucket:/, '') ?? ''
    if (source === 'keboola') {
      if (chosen) {
        const { buckets } = await cached(['tables'], () => client.connectionTables(chosen))
        if (!bucket) return buckets.map((b) => branch(b.id, b.name || b.id, b.tables.length))
        const found = buckets.find((b) => b.id === bucketId)
        return (found?.tables ?? []).flatMap((t) =>
          t.name ? [{ id: `${bucketId}.${t.name}`, name: t.name, meta: rowsText(t.rows) }] : [],
        )
      }
      const { tables } = await cached(['discover'], client.discoverTables)
      const groups = new Map<
        string,
        { name: string; tables: { name: string; rows?: number | null }[] }
      >()
      for (const t of tables ?? []) {
        const id = t.bucket_id || 'unknown'
        const group = groups.get(id) ?? { name: t.bucket_name || id, tables: [] }
        group.tables.push({ name: t.name || t.id || '', rows: t.row_count })
        groups.set(id, group)
      }
      if (!bucket) return [...groups].map(([id, g]) => branch(id, g.name, g.tables.length))
      return (groups.get(bucketId)?.tables ?? []).flatMap((t) =>
        t.name ? [{ id: `${bucketId}.${t.name}`, name: t.name, meta: rowsText(t.rows) }] : [],
      )
    }
    if (source === 'bigquery') {
      if (!bucket)
        return (await cached(['datasets'], client.bigqueryDatasets)).map((d) => ({
          id: `bucket:${d}`,
          name: d,
          branch: true,
          selectable: false,
        }))
      const tables = await cached(['tables', bucketId], () => client.bigqueryTables(bucketId))
      return tables.map((t) => ({
        id: `${bucketId}.${t.name}`,
        name: t.name,
        meta: t.tableType ?? undefined,
      }))
    }
    const schemas = await cached(['schemas'], client.snowflakeSchemas)
    if (!bucket) return schemas.map((s) => branch(s.name, s.name, s.tables.length))
    const found = schemas.find((s) => s.name === bucketId)
    return (found?.tables ?? []).map((t) => ({
      id: `${bucketId}.${t.name}`,
      name: t.name,
      meta: t.tableType ?? undefined,
    }))
  }

  const toggle = (pick: TreePick, on: boolean) => {
    const bucket = pick.trail[0]?.id.replace(/^bucket:/, '') ?? ''
    setPicked((current) => {
      const next = new Map(current)
      if (on)
        next.set(pick.node.id, {
          key: pick.node.id,
          bucket,
          table: pick.node.name,
          path: pick.path,
        })
      else next.delete(pick.node.id)
      return next
    })
  }

  const addManual = () => {
    const parts = splitManual(manual)
    if (!parts) {
      setManualError(`Enter it as “${spec.bucketLabel}”, with at least one dot.`)
      return
    }
    const key = `__manual.${manual.trim()}`
    setPicked((current) =>
      new Map(current).set(key, {
        key,
        bucket: parts.bucket,
        table: parts.table,
        path: manual.trim(),
      }),
    )
    setManual('')
    setManualError(null)
  }

  const connectionStep = connectionsQuery.isPending ? (
    <StateView state="loading" message={`Loading ${spec.label} connections…`} />
  ) : connectionsQuery.isError ? (
    <LoadFailed what={`the ${spec.label} connections`} query={connectionsQuery} />
  ) : connections.length === 0 ? (
    <Note tone="warn" action={{ label: 'Open data sources', href: '/admin/data-sources' }}>
      {`No ${spec.label} connection is pinned yet, so tables are read from the instance’s default ${spec.label} source. Connect one in Data sources to choose it here.`}
    </Note>
  ) : (
    <ChoiceList
      label="Connection"
      items={connections.map((s) => ({
        value: s.id,
        title: s.name,
        description: s.subtitle,
      }))}
      value={chosen}
      onChange={(value) => {
        patch({ connectionId: value })
        setPicked(new Map())
      }}
    />
  )

  const notConnected =
    connected.isSuccess && !connected.data.includes(source) ? (
      <Note tone="warn" action={{ label: 'Open data sources', href: '/admin/data-sources' }}>
        {`${spec.label} isn’t connected yet. Connect it in Data sources to browse its tables${source === 'databricks' ? '' : ', or add tables by name below'}.`}
      </Note>
    ) : null

  const manualPicks = [...picked.values()].filter((t) => t.key.startsWith('__manual.'))

  const tablesStep = (
    <>
      {notConnected}
      {spec.browse === 'manual' ? null : (
        <TreePicker
          key={`${source}:${chosen}`}
          label="Tables to register"
          rootLabel={
            source === 'keboola' ? 'Buckets' : source === 'bigquery' ? 'Datasets' : 'Schemas'
          }
          noun={{ one: 'table', other: 'tables' }}
          load={load}
          selected={new Set(picked.keys())}
          onToggle={toggle}
        />
      )}
      <FormGroup>
        <Label htmlFor="register-manual">Add a table by name</Label>
        <TextInput
          id="register-manual"
          value={manual}
          autoComplete="off"
          placeholder={spec.bucketLabel}
          onValueChange={setManual}
        />
        {manualError ? <FormGroup.Error role="alert">{manualError}</FormGroup.Error> : null}
        <Button
          type="button"
          variant="secondary"
          onClick={addManual}
          disabledReason={manual.trim() ? undefined : 'Enter a table name.'}
        >
          Add table
        </Button>
      </FormGroup>
      {manualPicks.map((t) => (
        <Checkbox
          key={t.key}
          checked
          onCheckedChange={() =>
            setPicked((current) => {
              const next = new Map(current)
              next.delete(t.key)
              return next
            })
          }
        >
          {t.path}
        </Checkbox>
      ))}
    </>
  )

  const tables = [...picked.values()]
  const live: RegisterForm = { ...form, connectionId: chosen, tables }
  const mode = SOURCES[source].modes.some((m) => m.value === form.mode)
    ? form.mode
    : spec.defaultMode

  const steps = [
    ...(spec.connectionPicker
      ? [
          {
            label: 'Source',
            body: (
              <>
                {notConnected}
                {connectionStep}
              </>
            ),
          },
        ]
      : []),
    {
      label: 'Tables',
      body: tablesStep,
      validate: () => (picked.size > 0 ? null : 'Tick at least one table to register.'),
    },
    {
      label: 'Configure',
      body: <ConfigureStep form={{ ...live, mode }} patch={patch} inheritLabel={inheritLabel} />,
      validate: () => validateRegister({ ...live, mode }),
    },
  ]

  return (
    <PanelSteps
      open={open}
      onOpenChange={onOpenChange}
      title={spec.title}
      subtitle={`Pick tables from ${spec.label} and choose how they are registered.`}
      label="Register steps"
      steps={steps}
      finishLabel={tables.length === 1 ? 'Register table' : `Register ${tables.length} tables`}
      busyLabel="Registering…"
      busy={busy}
      onFinish={() => onSubmit({ ...live, mode })}
    />
  )
}
