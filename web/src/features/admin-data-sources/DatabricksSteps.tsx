import { Checkbox, FormGroup, Label, TextInput } from '@keboola/design'
import {
  AppLink,
  EditableRows,
  FactList,
  Note,
  StateView,
  type EditableColumn,
} from '../../patterns'
import type { DbxForm, DbxRow } from './databricks'
import { useKeyedRows } from './keyedRows'
import type { Confirmations, SemanticNote, SfRefusal } from './snowflake'
import type { SourceConnection } from './types'

export interface DatabricksConnectBodyProps {
  form: DbxForm
  onForm: (form: DbxForm) => void
  connection: { data: SourceConnection | undefined; isPending: boolean; isError: boolean }
  refusal: SfRefusal | null
  confirm: Confirmations
  onConfirm: (confirm: Confirmations) => void
}

export function DatabricksConnectBody({
  form,
  onForm,
  connection,
  refusal,
  confirm,
  onConfirm,
}: DatabricksConnectBodyProps) {
  if (connection.isPending)
    return <StateView state="loading" message="Loading the Databricks connection…" />
  const row = connection.data
  const set = (key: 'host' | 'warehouseId' | 'catalog' | 'token') => (value: string) =>
    onForm({ ...form, [key]: value })
  return (
    <>
      {connection.isError && (
        <Note tone="warn">
          Could not load the saved Databricks connection. Saving creates a new default connection.
        </Note>
      )}
      {row?.has_secret ? (
        <FactList
          label="Stored credential"
          facts={[{ label: 'Credential', value: 'Token · vault' }]}
        />
      ) : row ? (
        <Note tone="warn" heading="No Databricks token stored yet">
          Save a token here first. Registering tables works, but nothing can query them until it is
          stored.
        </Note>
      ) : null}
      <FormGroup>
        <Label htmlFor="ds-dbx-host">Host</Label>
        <TextInput
          id="ds-dbx-host"
          value={form.host}
          onValueChange={set('host')}
          placeholder="https://dbc-a1b2c3d4-e5f6.cloud.databricks.com"
          autoComplete="off"
          spellCheck={false}
          required
        />
        <FormGroup.Help>Databricks workspace URL, https:// only, no path.</FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor="ds-dbx-warehouse">Warehouse ID</Label>
        <TextInput
          id="ds-dbx-warehouse"
          value={form.warehouseId}
          onValueChange={set('warehouseId')}
          placeholder="SQL warehouse ID"
          autoComplete="off"
          spellCheck={false}
          required
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="ds-dbx-catalog">Catalog</Label>
        <TextInput
          id="ds-dbx-catalog"
          value={form.catalog}
          onValueChange={set('catalog')}
          placeholder="main"
          autoComplete="off"
          spellCheck={false}
          required
        />
        <FormGroup.Help>
          The default Unity Catalog catalog. A table's schema is looked up inside it unless you name
          the catalog too.
        </FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor="ds-dbx-token">Token</Label>
        <TextInput
          id="ds-dbx-token"
          type="password"
          value={form.token}
          onValueChange={set('token')}
          placeholder={
            row?.has_secret
              ? 'Leave empty to keep the stored token'
              : 'Paste a Databricks access token'
          }
          autoComplete="off"
        />
        <FormGroup.Help>Stored write-only in the server vault.</FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Checkbox
          id="ds-dbx-semantic"
          checked={form.semantic}
          onCheckedChange={(on) => onForm({ ...form, semantic: on === true })}
        >
          Also sync semantic views (business metrics &amp; glossary)
        </Checkbox>
        <FormGroup.Help>
          Imports the workspace's Unity Catalog metric views, so metrics are computed with MEASURE()
          the way they are defined in Databricks.
        </FormGroup.Help>
      </FormGroup>
      {refusal && (
        <>
          <Note
            tone="danger"
            heading={
              refusal.kind === 'repoint'
                ? 'This repoints a live data source'
                : 'Widen Databricks access?'
            }
          >
            {refusal.text}
          </Note>
          <Checkbox
            id="ds-dbx-confirm"
            checked={refusal.kind === 'repoint' ? confirm.repoint : confirm.widen}
            onCheckedChange={(on) =>
              onConfirm(
                refusal.kind === 'repoint'
                  ? { ...confirm, repoint: on === true }
                  : { ...confirm, widen: on === true },
              )
            }
          >
            {refusal.kind === 'repoint' ? 'Yes, repoint' : 'Yes, widen access'}
          </Checkbox>
        </>
      )}
      <Note tone="neutral" heading="Saved queries on a SQL warehouse">
        Tables you add here are saved queries: the warehouse runs them on a schedule and the result
        is copied to parquet. For custom SQL, partitioning or metric views, use{' '}
        <AppLink href="/admin/tables">Tables</AppLink>.
      </Note>
    </>
  )
}

const DBX_COLUMNS: EditableColumn[] = [
  { id: 'schema', kind: 'text', header: 'Schema', placeholder: 'e.g. sales, or catalog.schema' },
  { id: 'table', kind: 'text', header: 'Table', placeholder: 'e.g. orders' },
]

export interface DatabricksTablesBodyProps {
  rows: readonly DbxRow[]
  waitNote: string | null
  semanticNote: SemanticNote | null
  newRowKey: () => string
  onRows: (rows: DbxRow[]) => void
}

export function DatabricksTablesBody({
  rows,
  waitNote,
  semanticNote,
  newRowKey,
  onRows,
}: DatabricksTablesBodyProps) {
  const shown = useKeyedRows(rows, (r) => r.key)
  const live = new Map(rows.map((r) => [r.key, r]))
  return (
    <>
      <p>
        Name the Databricks tables to register, schema (or catalog.schema) and table, one per row.
      </p>
      {waitNote && <Note tone="warn">{waitNote}</Note>}
      {semanticNote && <Note tone={semanticNote.tone}>{semanticNote.text}</Note>}
      <EditableRows<DbxRow>
        label="Databricks tables to register"
        rows={shown}
        rowKey={(r) => r.key}
        rowLabel={(r) => {
          const row = live.get(r.key) ?? r
          return row.table || row.schema || 'new row'
        }}
        columns={DBX_COLUMNS}
        initial={(r) => {
          const row = live.get(r.key) ?? r
          return { schema: row.schema, table: row.table }
        }}
        add={{
          label: 'Add another table',
          create: () => ({ key: newRowKey(), schema: '', table: '' }),
        }}
        removable
        empty="No rows. Add a table to register."
        onChange={(entries) =>
          onRows(
            entries.map(({ row, values }) => ({
              key: row.key,
              schema: values.schema ?? '',
              table: values.table ?? '',
            })),
          )
        }
      />
    </>
  )
}
