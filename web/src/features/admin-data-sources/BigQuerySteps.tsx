import { Checkbox, FormGroup, Label, Select, TextInput } from '@keboola/design'
import {
  AppLink,
  EditableRows,
  FactList,
  Note,
  StateView,
  type EditableColumn,
} from '../../patterns'
import { BQ_SERVICE_ACCOUNT, ENFORCEMENT_MODES, type BqRow, type EnforcementMode } from './bigquery'
import { useKeyedRows } from './keyedRows'
import type { SecretsStatus, SourceConnection } from './types'

interface Listing<T> {
  data: T | undefined
  isPending: boolean
  isError: boolean
}

const SOURCE_WORDS: Record<string, string> = { env: 'environment', vault: 'vault' }

export interface BigQueryConnectBodyProps {
  brand: string
  secrets: Listing<SecretsStatus>
  connection: Listing<SourceConnection | undefined>
  mode: EnforcementMode
  onMode: (mode: EnforcementMode) => void
  project: string
  onProject: (project: string) => void
  widen: readonly string[] | null
  confirmWiden: boolean
  onConfirmWiden: (on: boolean) => void
}

function Credentials({ secrets }: { secrets: Listing<SecretsStatus> }) {
  if (secrets.isError)
    return (
      <Note tone="warn">
        Could not check the BigQuery service account right now. Its status is on{' '}
        <AppLink href="/admin/datasource-credentials">Instance secrets</AppLink>.
      </Note>
    )
  if (secrets.isPending)
    return <StateView state="loading" message="Checking the service account…" />
  const account = secrets.data?.secrets.find((s) => s.name === BQ_SERVICE_ACCOUNT)
  if (account?.has_value)
    return (
      <FactList
        label="Credentials"
        facts={[
          {
            label: 'Credentials',
            value: `Service account · ${SOURCE_WORDS[account.source] ?? account.source}`,
          },
        ]}
      />
    )
  return (
    <Note
      tone="warn"
      heading="No BigQuery service account yet"
      action={{ label: 'Open Instance secrets', href: '/admin/datasource-credentials' }}
    >
      Set <code>{BQ_SERVICE_ACCOUNT}</code> in Instance secrets first. Registering works, but
      nothing can query these tables until it is there.
    </Note>
  )
}

export function BigQueryConnectBody({
  brand,
  secrets,
  connection,
  mode,
  onMode,
  project,
  onProject,
  widen,
  confirmWiden,
  onConfirmWiden,
}: BigQueryConnectBodyProps) {
  return (
    <>
      <p>
        BigQuery uses the instance-level service account: one credential for every dataset, managed
        in <AppLink href="/admin/datasource-credentials">Instance secrets</AppLink>.
      </p>
      <Credentials secrets={secrets} />
      {connection.isPending ? (
        <StateView state="loading" message="Loading the BigQuery connection…" />
      ) : (
        <>
          <FormGroup>
            <Label htmlFor="ds-bq-enforcement">Enforcement mode</Label>
            <Select
              id="ds-bq-enforcement"
              sizing="medium"
              items={ENFORCEMENT_MODES.map((m) => ({ value: m.value, label: m.label }))}
              value={mode}
              onValueChange={(value) => value && onMode(value as EnforcementMode)}
            />
            <FormGroup.Help>
              Service: every query runs as the service account and {brand} grants decide who sees
              which table. Passthrough: every query runs as the person asking, with their own
              BigQuery permissions. Passthrough needs every user to connect their Google account and
              hold <code>roles/bigquery.jobUser</code> on the billing project, and no materialized
              (saved-query) BigQuery tables. A table can override the mode in{' '}
              <AppLink href="/admin/tables">Tables</AppLink>.
            </FormGroup.Help>
          </FormGroup>
          {!connection.data && (
            <FormGroup>
              <Label htmlFor="ds-bq-project">Project</Label>
              <TextInput
                id="ds-bq-project"
                value={project}
                onValueChange={onProject}
                placeholder="your-gcp-project"
                autoComplete="off"
                spellCheck={false}
              />
              <FormGroup.Help>
                The GCP project your BigQuery data lives in. Saved as this instance's default
                BigQuery connection, which is where the enforcement mode is stored.
              </FormGroup.Help>
            </FormGroup>
          )}
          {connection.isError && (
            <Note tone="warn">
              Could not load the BigQuery connection, so the mode shown may not be the saved one.
            </Note>
          )}
        </>
      )}
      {widen && (
        <>
          <Note tone="danger" heading="Widen BigQuery access?">
            {`${widen.length === 0 ? 'BigQuery tables on this connection' : widen.length === 1 ? '1 BigQuery table' : `${widen.length} BigQuery tables`} would stop reading as each person and read with the connection’s service identity instead. People may then see rows and columns BigQuery denies them.${widen.length > 0 ? ` Tables: ${widen.join(', ')}.` : ''}`}
          </Note>
          <Checkbox
            id="ds-bq-widen"
            checked={confirmWiden}
            onCheckedChange={(on) => onConfirmWiden(on === true)}
          >
            Yes, widen access
          </Checkbox>
        </>
      )}
      <Note tone="neutral" heading="Live queries, cost-guarded">
        Tables you add here are registered as live queries: no copy, every query runs in BigQuery
        behind the scan cap. For a saved query (materialized SQL on a schedule), partitioning or
        custom SQL, use <AppLink href="/admin/tables">Tables</AppLink>, where the full editor stays.
      </Note>
    </>
  )
}

const BQ_COLUMNS: EditableColumn[] = [
  { id: 'dataset', kind: 'text', header: 'Dataset', placeholder: 'e.g. analytics' },
  { id: 'table', kind: 'text', header: 'Table', placeholder: 'e.g. events_raw' },
]

export interface BigQueryTablesBodyProps {
  rows: readonly BqRow[]
  registered: ReadonlySet<string>
  newRowKey: () => string
  onRows: (rows: BqRow[]) => void
}

export function BigQueryTablesBody({
  rows,
  registered,
  newRowKey,
  onRows,
}: BigQueryTablesBodyProps) {
  const shown = useKeyedRows(rows, (r) => r.key)
  const live = new Map(rows.map((r) => [r.key, r]))
  return (
    <>
      <p>
        Name the BigQuery tables to register, dataset and table, one per row. Datasets are not
        listed: the service account may see thousands.
      </p>
      <EditableRows<BqRow>
        label="BigQuery tables to register"
        rows={shown}
        rowKey={(r) => r.key}
        rowLabel={(r) => {
          const row = live.get(r.key) ?? r
          return row.table || row.dataset || 'new row'
        }}
        columns={BQ_COLUMNS}
        initial={(r) => {
          const row = live.get(r.key) ?? r
          return { dataset: row.dataset, table: row.table }
        }}
        add={{
          label: 'Add another table',
          create: () => ({ key: newRowKey(), dataset: '', table: '' }),
        }}
        removable
        empty="No rows. Add a table to register."
        onChange={(entries) =>
          onRows(
            entries.map(({ row, values }) => ({
              key: row.key,
              dataset: values.dataset ?? '',
              table: values.table ?? '',
            })),
          )
        }
      />
      {registered.size > 0 && (
        <Note tone="neutral">
          {`${registered.size === 1 ? '1 table is' : `${registered.size} tables are`} already registered in this run. Rows you add now register when you continue.`}
        </Note>
      )}
    </>
  )
}
